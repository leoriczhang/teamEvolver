import type { ReactNode } from "react";
import type { LucideIcon } from "lucide-react";

export function WorkspaceHero({ icon: Icon, tone = "lavender", label, title, description, tags, actions }: {
  icon: LucideIcon;
  tone?: "lavender" | "sage" | "honey" | "rose";
  label: string;
  title: ReactNode;
  description?: ReactNode;
  tags?: ReactNode;
  actions?: ReactNode;
}) {
  return <header className={`workspace-hero workspace-hero-${tone}`}>
    <Icon className="workspace-hero-art" aria-hidden="true" />
    <div className="min-w-0">
      <div className="workspace-kicker">{label}</div>
      <h2>{title}</h2>
      {description && <p>{description}</p>}
      {tags && <div className="workspace-tags">{tags}</div>}
    </div>
    {actions && <div className="workspace-hero-actions">{actions}</div>}
  </header>;
}

export function WorkspacePanelHeading({ title, actions }: { title: ReactNode; actions?: ReactNode }) {
  return <div className="workspace-panel-heading"><h2>{title}</h2>{actions}</div>;
}

export function WorkspaceMetrics({ label, items }: { label: string; items: Array<{
  label: string; value: ReactNode; Icon: LucideIcon;
}> }) {
  const tones = ["lavender", "sage", "honey", "rose"];
  return <dl className="workspace-metrics" aria-label={label}>
    {items.map(({ label: name, value, Icon }, index) => <div key={name}>
      <span className={`workspace-icon workspace-${tones[index % tones.length]}`}><Icon size={17} aria-hidden="true" /></span>
      <div><dt>{name}</dt><dd>{value}</dd></div>
    </div>)}
  </dl>;
}
