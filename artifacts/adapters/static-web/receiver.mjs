// Fixed operations for the installed receiver. Never forward an inbox packet
// here. The trusted caller owns the slot root, URL and authorization.
import { readFileSync } from "node:fs";
import { StaticWebSlots } from "./slots.mjs";

try {
  const { root, operation, args } = JSON.parse(readFileSync(0, "utf8"));
  const slots = new StaticWebSlots(root);
  let result;
  switch (operation) {
    case "install": result = await slots.install(args); break;
    case "read": result = await slots.readSlot(args.target); break;
    case "select": result = await slots.select(args); break;
    case "observe": result = await slots.observe(args); break;
    default: throw Error("UNKNOWN_OPERATION");
  }
  console.log(JSON.stringify(result));
} catch {
  process.exitCode = 1;
}
