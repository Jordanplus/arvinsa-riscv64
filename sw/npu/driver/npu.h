/* SPDX-License-Identifier: GPL-2.0 WITH Linux-syscall-note */
/*
 * How a program uses an NPU array of the platform: /dev/npu0, /dev/npu1, ...
 *
 * Only one program can have an array open. Opening resets it; its scratchpad, accumulator and weights then stay from one NPU_RUN to
 * the next. Memory for the array comes from NPU_ALLOC and mmap(), and lives until the file is closed and unmapped.
 *
 * During NPU_RUN the program must not touch the memory that the job names: the cache lines there belong to the array.
 */
#ifndef NPU_H
#define NPU_H
#include <linux/ioctl.h>
#include <linux/types.h>

struct npu_info {
	__u32 dim;		/* rows and columns of the array, bytes in a beat */
	__u32 sp_rows;		/* rows of the scratchpad */
	__u32 acc_rows;		/* rows of the accumulator */
	__u32 pad;
};

/* A piece of physically contiguous memory. */
struct npu_alloc {
	__u64 size;		/* in: bytes, rounded up to whole pages */
	__u64 offset;		/* out: where mmap() finds it, and what npu_piece counts from */
};

/* The three registers CMD_SP, CMD_ACC, CMD_PUSH: npu_core_spec.md of open-npu, chapters 8 and 9 */
struct npu_command {
	__u32 sp;
	__u32 acc;
	__u32 push;
};

/*
 * Memory for the next beats of a stream. All of it has to be inside one npu_alloc.
 *
 * kept: the first beats that the driver need not clean, 0 if in doubt. It cleans all of an npu_alloc at first, and later what a job names
 * behind `kept`, if the job is not refused. Since then nobody may have written to the cache lines of these beats: not the program, and
 * nobody for it, as in read(). Only the line that they share with the next beats of the piece may be written: it is cleaned with those.
 * If somebody has, the array may read what the program had there before, or the output may get lost. It never sees what is not the
 * program's.
 */
struct npu_piece {
	__u64 offset;
	__u32 beats;
	__u32 kept;
};

/*
 * Commands, the data for their LOADs in order, and room for the output of their STOREs in order. Returns when all is done.
 * EINVAL: a command that the array would refuse, one that reads rows which nobody has written since open(), or streams that are not exactly as long as the commands ask for. Nothing has
 * happened then. Memory that is both input and output of one job: the order is not defined. EIO, ETIMEDOUT: the array has been reset.
 */
struct npu_job {
	__u64 commands;		/* struct npu_command * */
	__u64 in;		/* struct npu_piece * */
	__u64 out;		/* struct npu_piece * */
	__u32 n_commands;
	__u32 n_in;
	__u32 n_out;
	__u32 pad;
};

#define NPU_INFO  _IOR('N', 0, struct npu_info)
#define NPU_ALLOC _IOWR('N', 1, struct npu_alloc)
#define NPU_RUN   _IOW('N', 2, struct npu_job)

#endif
