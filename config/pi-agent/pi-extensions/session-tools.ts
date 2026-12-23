import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import registerSessionSearch from "../../../tools/pi-session-search/index.ts";
import { registerRoutedTool } from "../../../libexec/pi-tool-execution.ts";

export default function sessionTools(pi: ExtensionAPI): void {
  const adapter = Object.create(pi) as ExtensionAPI;
  adapter.registerTool = (tool) => {
    const deferred = { ...tool, exposure: "deferred" as const, advertiseWhenDeferred: true };
    if (tool.name === "read_session") {
      registerRoutedTool(pi, deferred, {
        guest: { module: new URL("./read-session-worker.ts", import.meta.url).href, export: "readSessionWorker" },
        sandboxDefault: "host",
      });
    } else {
      pi.registerTool(deferred);
    }
  };
  registerSessionSearch(adapter);
}
