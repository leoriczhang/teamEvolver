import type { Candidate } from "../api/client";

export default function ReplayBlockerNotice({ blockers }: { blockers: Candidate["replay_blockers"] }) {
  if (!blockers?.length) return null;
  return <div role="status" className="my-2 text-sm text-muted-foreground">
    {blockers.map(({ connection_id, name }) => {
      const params = new URLSearchParams(window.location.search);
      params.delete("candidate");
      params.set("view", "evolution-settings");
      params.set("settings_tab", "replay");
      params.set("connection_id", connection_id);
      return <div key={connection_id}>「{name}」未开启 MA 回放。{" "}
        <a className="underline" href={`?${params}`}>前往设置</a></div>;
    })}
  </div>;
}
