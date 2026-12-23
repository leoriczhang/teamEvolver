import { Link2 } from "lucide-react";

export default function AgentProfileHelp() {
  return <div className="flex items-start gap-3 rounded-lg border bg-muted/30 px-3 py-3">
    <Link2 className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
    <div className="min-w-0 space-y-1">
      <p className="font-medium">同一台机器可以连接多个 TE</p>
      <p className="text-muted-foreground">
        在新版 te-connect 本机窗口选择「新增连接」，填写当前中台和租户的信息。每个连接独立保存。
        项目专用连接优先于全局连接，同等范围冲突时暂停自动上报。新版客户端可共用 Skill 目录，同名 Skill 用带连接名的本地名称分别安装。
      </p>
    </div>
  </div>;
}
