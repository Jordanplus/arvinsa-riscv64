// SPDX-License-Identifier: GPL-2.0
/*
 * Driver of the NPU arrays of the platform; the registers are described in platform/rv_npu.cc, the use in npu.h.
 *
 * The array does not see the caches of the harts. The memory is cached for the program, and the DMA API of Linux cleans and
 * invalidates it around a job: "dma-noncoherent" in the device tree makes it do that with cbo.*.
 * Waiting is always for an interrupt, never by reading a register again and again.
 */
#include <linux/bitmap.h>
#include <linux/dma-map-ops.h>
#include <linux/dma-mapping.h>
#include <linux/idr.h>
#include <linux/interrupt.h>
#include <linux/io.h>
#include <linux/miscdevice.h>
#include <linux/mod_devicetable.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/platform_device.h>
#include <linux/slab.h>
#include <linux/uaccess.h>
#include <linux/wait.h>
#include "npu.h"

/* registers */
#define CMD_SP		0x0000
#define CMD_ACC		0x0004
#define CMD_PUSH	0x0008
#define STATUS		0x000C
#define ERROR		0x0010
#define DIM		0x1000
#define RESET		0x1004
#define IRQ_STATUS	0x1008
#define IRQ_ENABLE	0x100C
#define IN		0x1010
#define OUT		0x1020
#define ADDR_LOW	0x0	/* of IN and OUT */
#define ADDR_HIGH	0x4
#define BEATS		0x8
#define QUEUE_WAIT	0x1030

#define IN_DONE		BIT(0)
#define OUT_DONE	BIT(1)
#define DMA_ERROR	BIT(2)
#define QUEUE_READY	BIT(3)

#define QUEUE		12	/* commands that the array takes at a time */
#define REFILL		6	/* free entries that are worth an interrupt */
#define MAX_COMMANDS	(1u << 20)
#define MAX_PIECES	(1u << 16)
#define PATIENCE	(10 * HZ)	/* without any interrupt */

enum { LOAD = 1, MATMUL = 2, STORE = 3 };

struct npu_buffer {
	struct list_head list;
	u64 offset;
	size_t size;
	struct page *page;
	dma_addr_t dma;
};

/*
 * What a job may read. Reset leaves the memories of the array as they are, so a row that nobody has written since may hold the
 * results of another program; the specification forbids reading it too (npu_core_spec.md, 5.2).
 */
struct contents {
	bool weights;
	DECLARE_BITMAP(sp, 128 * 64);
	DECLARE_BITMAP(acc, 16 * 64);
};

struct npu {
	struct device *dev;
	void __iomem *regs;
	struct miscdevice misc;
	char name[16];
	int irq, id;
	unsigned long open;	/* bit 0 */
	u32 dim;
	wait_queue_head_t wait;
	atomic_t events;	/* bits of IRQ_STATUS that nobody has looked at */
	struct mutex list_lock;	/* for buffers. mmap() takes it below mmap_lock, so nothing that can fault may happen under it */
	struct list_head buffers;	/* grows until the last close */
	struct mutex lock;	/* one ioctl at a time, and everything below */
	u64 next;		/* offset of the next buffer */
	struct contents now, after;	/* after: the job that is being checked */
};

/* One direction of a job */
struct stream {
	struct npu_piece *piece;
	u32 count, next;
	u32 channel, done;
	enum dma_data_direction dir;
	bool busy;
};

static DEFINE_IDA(npu_ids);

static irqreturn_t npu_irq(int irq, void *data)
{
	struct npu *npu = data;
	u32 events = readl(npu->regs + IRQ_STATUS);

	if (!events)
		return IRQ_NONE;
	writel(events, npu->regs + IRQ_STATUS);
	atomic_or(events, &npu->events);
	wake_up(&npu->wait);
	return IRQ_HANDLED;
}

static void npu_reset(struct npu *npu)
{
	writel(1, npu->regs + RESET);
	readl(npu->regs + DIM);	/* so that the reset has arrived */
	synchronize_irq(npu->irq);
	atomic_set(&npu->events, 0);
	memset(&npu->now, 0, sizeof(npu->now));
	writel(IN_DONE | OUT_DONE | DMA_ERROR | QUEUE_READY, npu->regs + IRQ_ENABLE);
}

static bool npu_written(const unsigned long *map, u32 size, u32 first, u32 rows)
{
	return first + rows <= size && find_next_zero_bit(map, first + rows, first) >= first + rows;
}

/* What the array would refuse (npu_core_spec.md, table 9-3), and reading what is not written; counts the beats of the two streams */
static int npu_check(struct npu *npu, const struct npu_command *c, u32 n, u64 *in, u64 *out)
{
	const u32 sp_rows = 128 * npu->dim, acc_rows = 16 * npu->dim;
	struct contents *a = &npu->after;

	*a = npu->now;
	for (; n; n--, c++) {
		const u32 rows = c->push >> 16, sp = c->sp & 0xFFFF, w = c->sp >> 16, acc = c->acc & 0xFFFF;

		if (!rows)
			return -EINVAL;
		switch (c->push & 3) {
		case LOAD:
			if (sp + rows > sp_rows)
				return -EINVAL;
			bitmap_set(a->sp, sp, rows);
			*in += rows;
			break;
		case MATMUL:
			if (rows > npu->dim || acc + rows > acc_rows)
				return -EINVAL;
			if (!npu_written(a->sp, sp_rows, sp, rows))
				return -EINVAL;
			if (c->push & BIT(2)) {
				if (!npu_written(a->sp, sp_rows, w, npu->dim))
					return -EINVAL;
				a->weights = true;
			}
			if (!a->weights)
				return -EINVAL;
			if ((c->push & BIT(3)) && !npu_written(a->acc, acc_rows, acc, rows))
				return -EINVAL;
			bitmap_set(a->acc, acc, rows);
			break;
		case STORE:
			if (!npu_written(a->acc, acc_rows, acc, rows))
				return -EINVAL;
			*out += c->push & BIT(4) ? 4 * rows : rows;
			break;
		default:
			return -EINVAL;
		}
	}
	return 0;
}

static struct npu_buffer *npu_find(struct npu *npu, u64 offset, u64 size)
{
	struct npu_buffer *b, *found = NULL;

	mutex_lock(&npu->list_lock);
	list_for_each_entry(b, &npu->buffers, list)
		if (offset >= b->offset && size <= b->size && offset - b->offset <= b->size - size)
			found = b;
	mutex_unlock(&npu->list_lock);
	return found;
}

/* Copies the pieces and puts the address of the DMA in place of the offset */
static int npu_pieces(struct npu *npu, struct stream *s, u64 user, u64 beats)
{
	struct npu_buffer *b;
	u32 i;

	if (s->count > MAX_PIECES)
		return -EINVAL;
	if (s->count) {
		s->piece = vmemdup_array_user(u64_to_user_ptr(user), s->count, sizeof(*s->piece));
		if (IS_ERR(s->piece))
			return PTR_ERR(s->piece);
	}
	for (i = 0; i < s->count; i++) {
		struct npu_piece *p = &s->piece[i];

		b = npu_find(npu, p->offset, (u64)p->beats * npu->dim);
		if (!b || !p->beats || p->beats > beats || p->kept > p->beats)
			return -EINVAL;
		beats -= p->beats;
		p->offset = b->dma + (p->offset - b->offset);
	}
	return beats ? -EINVAL : 0;
}

static void npu_sync(struct npu *npu, const struct stream *s, bool for_device)
{
	u32 i;

	for (i = 0; i < s->count; i++) {
		const size_t size = (size_t)s->piece[i].beats * npu->dim, kept = (size_t)s->piece[i].kept * npu->dim;

		if (for_device && kept < size)
			dma_sync_single_for_device(npu->dev, s->piece[i].offset + kept, size - kept, s->dir);
		if (!for_device)
			dma_sync_single_for_cpu(npu->dev, s->piece[i].offset, size, s->dir);
	}
}

/* Starts the next piece when the one before is done. Returns whether the stream has something left */
static bool npu_feed(struct npu *npu, struct stream *s, u32 events)
{
	void __iomem *channel = npu->regs + s->channel;

	if (events & s->done)
		s->busy = false;
	if (!s->busy && s->next < s->count) {
		const struct npu_piece *p = &s->piece[s->next++];

		writel(lower_32_bits(p->offset), channel + ADDR_LOW);
		writel(upper_32_bits(p->offset), channel + ADDR_HIGH);
		writel(p->beats, channel + BEATS);
		s->busy = true;
	}
	return s->busy;
}

static int npu_execute(struct npu *npu, const struct npu_command *c, u32 n, struct stream *in, struct stream *out)
{
	u32 sent = 0, room = 0, events = 0;
	bool busy;
	long left;

	for (;;) {
		if (events & DMA_ERROR) {
			dev_err(npu->dev, "DMA error, ERROR %#x\n", readl(npu->regs + ERROR));
			return -EIO;
		}
		while (sent < n) {
			if (!room)
				room = readl(npu->regs + STATUS);
			if (!room)
				break;
			writel(c[sent].sp, npu->regs + CMD_SP);
			writel(c[sent].acc, npu->regs + CMD_ACC);
			writel(c[sent].push, npu->regs + CMD_PUSH);
			sent++;
			room--;
		}
		busy = npu_feed(npu, in, events);
		busy |= npu_feed(npu, out, events);
		if (sent < n) {
			writel(REFILL, npu->regs + QUEUE_WAIT);
		} else if (!busy) {
			if (readl(npu->regs + STATUS) == QUEUE)
				break;
			writel(QUEUE, npu->regs + QUEUE_WAIT);
		}
		left = wait_event_killable_timeout(npu->wait, atomic_read(&npu->events), PATIENCE);
		if (left < 0)
			return -EINTR;
		if (!left) {
			dev_err(npu->dev, "no interrupt: %u of %u commands sent, %u free, ERROR %#x, %u and %u beats left\n", sent, n,
				readl(npu->regs + STATUS), readl(npu->regs + ERROR), readl(npu->regs + IN + BEATS), readl(npu->regs + OUT + BEATS));
			return -ETIMEDOUT;
		}
		events = atomic_xchg(&npu->events, 0);
	}
	events = readl(npu->regs + ERROR);
	if (events) {
		dev_err(npu->dev, "a command was refused, ERROR %#x\n", events);
		return -EIO;
	}
	return 0;
}

static int npu_run(struct npu *npu, const struct npu_job *job)
{
	struct stream in = { .count = job->n_in, .channel = IN, .done = IN_DONE, .dir = DMA_TO_DEVICE };
	struct stream out = { .count = job->n_out, .channel = OUT, .done = OUT_DONE, .dir = DMA_FROM_DEVICE };
	struct npu_command *c;
	u64 beats_in = 0, beats_out = 0;
	int ret;

	if (!job->n_commands || job->n_commands > MAX_COMMANDS)
		return -EINVAL;
	c = vmemdup_array_user(u64_to_user_ptr(job->commands), job->n_commands, sizeof(*c));
	if (IS_ERR(c))
		return PTR_ERR(c);
	ret = npu_check(npu, c, job->n_commands, &beats_in, &beats_out);
	if (!ret)
		ret = npu_pieces(npu, &in, job->in, beats_in);
	if (!ret)
		ret = npu_pieces(npu, &out, job->out, beats_out);
	if (!ret) {
		npu->now = npu->after;
		npu_sync(npu, &in, true);
		npu_sync(npu, &out, true);
		ret = npu_execute(npu, c, job->n_commands, &in, &out);
		if (ret)
			npu_reset(npu);
		npu_sync(npu, &in, false);
		npu_sync(npu, &out, false);
	}
	if (!IS_ERR(in.piece))
		kvfree(in.piece);
	if (!IS_ERR(out.piece))
		kvfree(out.piece);
	kvfree(c);
	return ret;
}

static int npu_new_buffer(struct npu *npu, struct npu_alloc *a)
{
	struct npu_buffer *b;

	if (!a->size || a->size > SZ_2G)
		return -EINVAL;
	b = kzalloc(sizeof(*b), GFP_KERNEL);
	if (!b)
		return -ENOMEM;
	b->size = PAGE_ALIGN(a->size);
	b->page = dma_alloc_pages(npu->dev, b->size, &b->dma, DMA_BIDIRECTIONAL, GFP_KERNEL | __GFP_NOWARN);
	if (!b->page) {
		kfree(b);
		return -ENOMEM;
	}
	/* It comes cleared, but the zeros may still be in the caches, and what another program has left in the memory. `kept` must not show that */
	dma_sync_single_for_device(npu->dev, b->dma, b->size, DMA_TO_DEVICE);
	b->offset = npu->next;
	npu->next += b->size;
	mutex_lock(&npu->list_lock);
	list_add_tail(&b->list, &npu->buffers);
	mutex_unlock(&npu->list_lock);
	a->offset = b->offset;
	return 0;
}

static struct npu *to_npu(struct file *file)
{
	return container_of(file->private_data, struct npu, misc);
}

static long npu_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
	struct npu *npu = to_npu(file);
	void __user *user = (void __user *)arg;
	union {
		struct npu_info info;
		struct npu_alloc alloc;
		struct npu_job job;
	} u = {};
	long ret = 0;

	if (cmd != NPU_INFO && cmd != NPU_ALLOC && cmd != NPU_RUN)
		return -ENOTTY;
	if ((_IOC_DIR(cmd) & _IOC_WRITE) && copy_from_user(&u, user, _IOC_SIZE(cmd)))
		return -EFAULT;
	if (mutex_lock_killable(&npu->lock))
		return -EINTR;
	switch (cmd) {
	case NPU_INFO:
		u.info = (struct npu_info){ .dim = npu->dim, .sp_rows = 128 * npu->dim, .acc_rows = 16 * npu->dim };
		break;
	case NPU_ALLOC:
		ret = npu_new_buffer(npu, &u.alloc);
		break;
	case NPU_RUN:
		ret = npu_run(npu, &u.job);
		break;
	}
	mutex_unlock(&npu->lock);
	if (!ret && (_IOC_DIR(cmd) & _IOC_READ) && copy_to_user(user, &u, _IOC_SIZE(cmd)))
		ret = -EFAULT;
	return ret;
}

static int npu_mmap(struct file *file, struct vm_area_struct *vma)
{
	struct npu *npu = to_npu(file);
	const size_t size = vma->vm_end - vma->vm_start;
	struct npu_buffer *b;

	if (!(vma->vm_flags & VM_SHARED))
		return -EINVAL;
	b = npu_find(npu, (u64)vma->vm_pgoff << PAGE_SHIFT, size);
	if (!b)
		return -EINVAL;
	vma->vm_pgoff -= b->offset >> PAGE_SHIFT;
	return dma_mmap_pages(npu->dev, vma, b->size, b->page);
}

static int npu_open(struct inode *inode, struct file *file)
{
	struct npu *npu = to_npu(file);

	if (test_and_set_bit(0, &npu->open))
		return -EBUSY;
	npu_reset(npu);
	return 0;
}

/* After the last close and munmap */
static int npu_release(struct inode *inode, struct file *file)
{
	struct npu *npu = to_npu(file);
	struct npu_buffer *b, *next;

	npu_reset(npu);
	list_for_each_entry_safe(b, next, &npu->buffers, list) {
		dma_free_pages(npu->dev, b->size, b->page, b->dma, DMA_BIDIRECTIONAL);
		kfree(b);
	}
	INIT_LIST_HEAD(&npu->buffers);
	npu->next = 0;
	clear_bit_unlock(0, &npu->open);
	return 0;
}

static const struct file_operations npu_fops = {
	.owner = THIS_MODULE,
	.open = npu_open,
	.release = npu_release,
	.unlocked_ioctl = npu_ioctl,
	.mmap = npu_mmap,
};

static int npu_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct npu *npu = devm_kzalloc(dev, sizeof(*npu), GFP_KERNEL);
	int ret;

	if (!npu)
		return -ENOMEM;
	npu->dev = dev;
	platform_set_drvdata(pdev, npu);
	init_waitqueue_head(&npu->wait);
	mutex_init(&npu->lock);
	mutex_init(&npu->list_lock);
	INIT_LIST_HEAD(&npu->buffers);
	npu->regs = devm_platform_ioremap_resource(pdev, 0);
	if (IS_ERR(npu->regs))
		return PTR_ERR(npu->regs);
	ret = dma_set_mask_and_coherent(dev, DMA_BIT_MASK(64));
	if (ret)
		return ret;
	npu->dim = readl(npu->regs + DIM);
	if (npu->dim != 4 && npu->dim != 16 && npu->dim != 64)
		return dev_err_probe(dev, -ENODEV, "DIM is %u\n", npu->dim);
	writel(1, npu->regs + RESET);
	npu->irq = platform_get_irq(pdev, 0);
	if (npu->irq < 0)
		return npu->irq;
	ret = devm_request_irq(dev, npu->irq, npu_irq, 0, dev_name(dev), npu);
	if (ret)
		return ret;
	npu->id = ida_alloc(&npu_ids, GFP_KERNEL);
	if (npu->id < 0)
		return npu->id;
	snprintf(npu->name, sizeof(npu->name), "npu%d", npu->id);
	npu->misc = (struct miscdevice){ .minor = MISC_DYNAMIC_MINOR, .name = npu->name, .fops = &npu_fops, .parent = dev };
	ret = misc_register(&npu->misc);
	if (ret) {
		ida_free(&npu_ids, npu->id);
		return ret;
	}
	dev_info(dev, "%s: %u x %u, %s\n", npu->name, npu->dim, npu->dim, dev_is_dma_coherent(dev) ? "coherent" : "caches are cleaned by cbo.*");
	return 0;
}

/* Only when the module goes: an open file holds the module, and unbinding by hand is not offered */
static void npu_remove(struct platform_device *pdev)
{
	struct npu *npu = platform_get_drvdata(pdev);

	misc_deregister(&npu->misc);
	ida_free(&npu_ids, npu->id);
}

static const struct of_device_id npu_match[] = {
	{ .compatible = "arvinsa,npu-array" },
	{}
};
MODULE_DEVICE_TABLE(of, npu_match);

static struct platform_driver npu_driver = {
	.probe = npu_probe,
	.remove = npu_remove,
	.driver = { .name = "npu", .of_match_table = npu_match, .suppress_bind_attrs = true },
};
module_platform_driver(npu_driver);

MODULE_DESCRIPTION("NPU arrays of the arvinsa-riscv64 platform");
MODULE_LICENSE("GPL");
