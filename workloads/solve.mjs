// In the task's container, for solve.py: runs the tools of Pi without Pi's agent. A line of JSON in, a line of JSON out.
import { createInterface } from "node:readline";
import { createCodingTools } from "/opt/pi/pi-coding-agent/dist/index.js";

const tools = Object.fromEntries(createCodingTools(process.cwd()).map((t) => [t.name, t]));
const say = (x) => process.stdout.write(JSON.stringify(x) + "\n");
say({ ready: Object.keys(tools) });
for await (const line of createInterface({ input: process.stdin })) {
  const { n, name, input } = JSON.parse(line);
  try {
    const t = tools[name];
    const r = await t.execute(`step_${n}`, t.prepareArguments?.(input) ?? input);
    say({ n, content: r.content, error: r.isError ?? false });
  } catch (e) {  // as Pi's agent loop does it
    say({ n, content: [{ type: "text", text: e instanceof Error ? e.message : String(e) }], error: true });
  }
}
process.exit(0);
