export function bindingStatus(skill: {
  version?: number | string | null;
  agents?: string[];
  bound_version?: string | null;
  bound_versions?: Record<string, string>;
}): { label: string; tone: "green" | "amber"; versions: string } {
  const byAgent = skill.bound_versions || {};
  const versions = Object.values(byAgent);
  if (!versions.length && skill.bound_version != null) versions.push(skill.bound_version);
  const unknown = skill.bound_version == null &&
    skill.agents?.some(agent => !Object.prototype.hasOwnProperty.call(byAgent, agent));
  if (unknown) {
    const known = [...new Set(versions)].map(version => `v${version}`);
    return {
      label: known.length ? "已挂载，部分版本未确认" : "已挂载，版本未确认",
      tone: "amber",
      versions: [...known, "未确认"].join("、"),
    };
  }
  if (!versions.length) return { label: "已发布，未挂载", tone: "amber", versions: "—" };
  const current = versions.filter(version => String(version) === String(skill.version)).length;
  return {
    label: current === versions.length ? "已挂载" : current ? "部分成员未更新" : "已挂载旧版本",
    tone: current === versions.length ? "green" : "amber",
    versions: [...new Set(versions)].map(version => `v${version}`).join("、"),
  };
}
