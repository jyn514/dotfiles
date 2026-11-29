import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const timeZone = "Europe/Berlin";

export default function localTime(pi: ExtensionAPI) {
  const clock = new Intl.DateTimeFormat("en-GB", {
    timeZone,
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });

  pi.on("before_agent_start", (event) => {
    if (event.messageType !== "user") return;

    const time = clock.format(new Date());
    return {
      message: {
        customType: "local-time",
        content: `Local time at the start of this turn: ${time} (${timeZone}).`,
        display: false,
      },
    };
  });
}
