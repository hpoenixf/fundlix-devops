// Fixed operations for the installed receiver. Never forward an inbox packet
// here. The trusted caller owns the slot root, URL and authorization.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { StaticWebBundleSlots, StaticWebSlots } from "./slots.mjs";

try {
  const { root, operation, args, profile } = JSON.parse(readFileSync(0, "utf8"));
  const slots = profile === undefined ? new StaticWebSlots(root) : new StaticWebBundleSlots(root, profile);
  let result;
  switch (operation) {
    case "current": result = await slots.current(); break;
    case "install": {
      if (profile === undefined) {
        result = await slots.install(args);
      } else {
        // The bounded control packet carries a private staging directory.
        // Only numeric inputs and the explicit profile reach the installer.
        const files = Object.fromEntries(slots.profile.map((name, i) => [name, join(args.directory, String(i))]));
        const manifest = JSON.parse(readFileSync(join(args.directory, "manifest.json"), "utf8"));
        result = await slots.install({files, manifest, digest: args.digest});
      }
      break;
    }
    case "read": result = await slots.readSlot(args.target); break;
    case "select": result = await slots.select(args); break;
    case "observe": result = await slots.observe(args); break;
    default: throw Error("UNKNOWN_OPERATION");
  }
  console.log(JSON.stringify(result));
} catch {
  process.exitCode = 1;
}
