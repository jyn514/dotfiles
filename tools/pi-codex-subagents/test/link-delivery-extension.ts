/** Seeds one admitted worker conversation through the real private manager bridge. */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { LINK_DISCOVER, LINK_VERSION, type LinkDiscovery, type LinkWorkerIntegration } from "../link.ts";

export default function linkDeliveryFixture(pi: ExtensionAPI): void {
  pi.registerTool({
    name: "faux_deliver_link", label: "Seed private link delivery", description: "Test a single addressed manager delivery.",
    parameters: Type.Object({ workerId: Type.String(), taskName: Type.String(), id: Type.String(),
      from: Type.String(), fromSessionId: Type.String(), content: Type.String() }),
    async execute(_id, { workerId, taskName, ...message }, _signal, _update, ctx) {
      let integration: LinkWorkerIntegration | undefined;
      pi.events.emit(LINK_DISCOVER, { version: LINK_VERSION, ownerSessionId: ctx.sessionManager.getSessionId(),
        provide(value) { integration = value; } } satisfies LinkDiscovery);
      if (!integration) throw new Error("Missing manager bridge");
      const details = await integration.reply({ workerId, taskName }, message);
      return { content: [{ type: "text", text: details.status }], details };
    },
  });
}
