// @vitest-environment jsdom
import { api } from "@/api/client";
import PromptStudioView from "@/features/skills/PromptStudioView";
import "@testing-library/jest-dom/vitest";
import { cleanup,fireEvent,render,screen,waitFor,within } from "@testing-library/react";
import { afterEach,expect,it,vi } from "vitest";

vi.mock("@/api/client", () => ({ api: vi.fn() }));
vi.mock("@/lib/toast", () => ({ toastErr: vi.fn(), toastOk: vi.fn() }));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  window.localStorage.clear();
});

it("confirms enabling the blacklist feature without changing the selected prompt version", async () => {
  const settings = "/api/skill-evolution/settings";
  vi.mocked(api).mockImplementation(async (path, init) => {
    if (path === "/api/skill-evolution/pipeline") return { nodes: [], edges: [] };
    if (path === "/api/skill-evolution/session-samples?limit=50") return { sessions: [] };
    if (path === "/api/skill-evolution/prompts") return { prompts: [{ id: "evolution_blacklist", label: "进化黑名单" }] };
    if (path === settings) return {
      revision: init?.method === "PUT" ? 5 : 4,
      evolve: { evolution_blacklist_enabled: init?.method === "PUT" },
      validation: {},
    };
    if (path === "/api/skill-evolution/prompts/evolution_blacklist" && !init) return {
      id: "evolution_blacklist", label: "进化黑名单", revision: 4, text_only: true,
      active_version: 1, versions: [{ version: 1, name: "团队规则", body: "当前正文" }],
      default_prompt: "默认正文", effective_prompt: "当前正文",
    };
    throw Error(String(path));
  });
  render(<PromptStudioView active centralizedSettings user={{ id: "admin", role: "admin" }} />);
  fireEvent.click(await screen.findByRole("button", { name: "启用功能" }));
  const dialog = screen.getByRole("dialog", { name: "确认启用进化黑名单功能" });
  expect(vi.mocked(api).mock.calls.every(([, init]) => init?.method !== "PUT")).toBe(true);
  fireEvent.click(within(dialog).getByRole("button", { name: "确认启用" }));
  expect(await screen.findByText("已开启")).toBeVisible();
  expect(screen.getByDisplayValue("当前正文")).toBeVisible();
  expect(vi.mocked(api).mock.calls.filter(([, init]) => init?.method === "PUT")).toEqual([
    [settings, expect.objectContaining({ body: JSON.stringify({ revision: 4, evolve: { evolution_blacklist_enabled: true } }) })],
  ]);
});

it("previews a historical version without changing the editor and explicitly activates it", async () => {
  const url = "/api/skill-evolution/prompts/experience_manual";
  const versions = [{version: 2, name: "新版", body: "第二版正文"}, {version: 1, name: "首版", body: "第一版正文"}];
  const writes: unknown[] = [];
  let active = 2;
  vi.mocked(api).mockImplementation(async (path, init) => {
    if (path === "/api/skill-evolution/pipeline") return {nodes: [], edges: []};
    if (path === "/api/skill-evolution/prompts") return {prompts: [{id: "experience_manual", label: "经验提炼"}]};
    if (path === "/api/skill-evolution/settings") return {revision: 4, evolve: {}, validation: {}};
    if (path === "/api/skill-evolution/session-samples?limit=50") return {sessions: []};
    if (path !== url) throw Error(String(path));
    if (init?.method === "PUT") {
      const body = JSON.parse(String(init.body));
      writes.push(body);
      if (body.prompt) {
        active = 3;
        versions.unshift({version: active, name: body.version_name, body: body.prompt});
      } else if (body.use_version !== undefined) active = body.use_version;
      else versions.find(v => v.version === active)!.name = body.version_name;
    }
    return {id: "experience_manual", label: "经验提炼", active_version: active, versions, revision: 4,
      text_only: true, default_prompt: "默认正文", effective_prompt: versions.find(v => v.version === active)?.body};
  });
  render(<PromptStudioView active centralizedSettings user={{id: "admin", role: "admin"}} />);
  const select = await screen.findByLabelText("查看版本");
  fireEvent.change(select, {target: {value: "1"}});
  expect(screen.getByDisplayValue("第二版正文")).toBeVisible();
  expect(screen.getByText("第一版正文")).toBeVisible();
  expect(writes).toEqual([]);
  fireEvent.click(screen.getByRole("button", {name: "使用此版本"}));
  expect(await screen.findByDisplayValue("第一版正文")).toBeVisible();
  expect(writes).toEqual([{expected_revision: 4, use_version: 1}]);
  const name = screen.getByRole("textbox", {name: "版本名称"});
  const save = screen.getByRole("button", {name: "保存并生效"});
  expect(name).toHaveValue("首版");
  expect(save).toBeDisabled();
  fireEvent.change(name, {target: {value: "重命名"}});
  expect(screen.getByText("仅重命名 v1，不创建新版")).toBeVisible();
  fireEvent.change(name, {target: {value: ""}});
  fireEvent.change(screen.getByDisplayValue("第一版正文"), {target: {value: "新正文"}});
  const date = new Date().toISOString().slice(0, 10);
  expect(screen.getByText(`将创建 v3 · ${date}`)).toBeVisible();
  fireEvent.click(screen.getByRole("button", {name: "首版"}));
  fireEvent.change(screen.getByRole("textbox", {name: "当前生效版本名称"}), {target: {value: "已核验"}});
  fireEvent.click(screen.getByRole("button", {name: "保存名称"}));
  expect(await screen.findByRole("button", {name: "已核验"})).toBeVisible();
  expect(screen.getByDisplayValue("新正文")).toBeVisible();
  expect(writes[1]).toEqual({expected_revision: 4, version_name: "已核验"});
  fireEvent.click(save);
  await waitFor(() => expect(name).toHaveValue(date));
  expect(writes[2]).toEqual({expected_revision: 4, prompt: "新正文", version_name: date});
});

it("loads the skill pipeline and prompts for editing", async () => {
  vi.mocked(api).mockImplementation(async (path: string) => {
    if (path === "/api/skill-evolution/pipeline") {
      return {
        nodes: [
          {
            id: "ingest",
            label: "会话入队 Ingest",
            kind: "io",
            description: "输入会话",
          },
          {
            id: "summarize",
            label: "会话总结 Summarize",
            kind: "llm",
            prompt_id: "summarize",
            description: "总结会话",
          },
          {
            id: "judge",
            label: "会话评分 Judge",
            kind: "llm",
            prompt_id: "judge",
            description: "评估会话",
          },
        ],
        edges: [
          { from: "ingest", to: "summarize" },
          { from: "summarize", to: "judge" },
        ],
      };
    }
    if (path === "/api/skill-evolution/prompts") {
      return {
        prompts: [
          {
            id: "summarize",
            label: "会话总结 Summarize",
            description: "总结会话",
            module: "team_skills.evolution.stages.summarize",
            symbol: "_SUMMARIZE_SESSION_SYSTEM",
            temperature: 0.2,
            max_tokens: 8192,
            model: "",
            settings_overridden: false,
            injects_shared_blocks: false,
            overridden: false,
            char_count: 14,
            default_char_count: 14,
          },
          {
            id: "judge",
            label: "会话评分 Judge",
            description: "评估会话",
            module: "team_skills.evolution.stages.judge",
            symbol: "_JUDGE_SYSTEM",
            temperature: 0.1,
            max_tokens: 8192,
            model: "",
            settings_overridden: false,
            injects_shared_blocks: false,
            overridden: false,
            char_count: 12,
            default_char_count: 12,
          },
        ],
      };
    }
    if (path === "/api/skill-evolution/session-samples?limit=50") {
      return { sessions: [] };
    }
    if (path === "/api/skill-evolution/settings") {
      return {
        evolve: {
          evolution_max_sessions: 100,
          min_group_sessions: 2,
          min_group_users: 2,
          evolution_trigger_mode: "manual",
          evolution_interval_seconds: 600,
          bundle_edit_max_bytes: 262144,
          bundle_prompt_max_bytes: 786432,
          bundle_allow_delete: true,
        },
        validation: {
          auto_evaluate: true,
          publish_mode: "manual",
        },
      };
    }
    if (path === "/api/skill-evolution/trigger") {
      return { job_id: "evolve:test", status_url: "/api/jobs/evolve:test" };
    }
    if (path === "/api/skill-evolution/preview") {
      return { eligible: 150, batch: 100, remaining: 50, limit: 100, mode: "manual" };
    }
    if (path === "/api/skill-evolution/prompts/summarize") {
      return {
        id: "summarize",
        label: "会话总结 Summarize",
        description: "总结会话",
        module: "team_skills.evolution.stages.summarize",
        symbol: "_SUMMARIZE_SESSION_SYSTEM",
        temperature: 0.2,
        max_tokens: 8192,
        model: "",
        default_temperature: 0.2,
        default_max_tokens: 8192,
        settings_overridden: false,
        injects_shared_blocks: false,
        variables: ["session"],
        overridden: false,
        default_prompt: "DEFAULT SUMMARY PROMPT",
        effective_prompt: "CURRENT SUMMARY PROMPT",
        expanded_prompt: "CURRENT SUMMARY PROMPT",
      };
    }
    if (path === "/api/skill-evolution/prompts/judge") {
      return {
        id: "judge",
        label: "会话评分 Judge",
        description: "评估会话",
        module: "team_skills.evolution.stages.judge",
        symbol: "_JUDGE_SYSTEM",
        temperature: 0.1,
        max_tokens: 8192,
        model: "",
        default_temperature: 0.1,
        default_max_tokens: 8192,
        settings_overridden: false,
        injects_shared_blocks: false,
        variables: ["session"],
        overridden: false,
        default_prompt: "DEFAULT JUDGE PROMPT",
        effective_prompt: "CURRENT JUDGE PROMPT",
        expanded_prompt: "CURRENT JUDGE PROMPT",
        entity_reference_addendum: "直接使用 <skill>SkillName</skill> 或 <session>SessionID</session>。",
      };
    }
    throw new Error(`unexpected request: ${path}`);
  });

  render(
    <PromptStudioView
      active
      user={{ id: "admin", display_name: "Admin", role: "admin" }}
    />,
  );

  const stageNode = await screen.findByTitle("评估会话");
  fireEvent.click(stageNode);

  expect(await screen.findByDisplayValue("CURRENT JUDGE PROMPT")).toBeVisible();
  expect(screen.getByRole("region", { name: "实体引用规则" })).toHaveTextContent(
    "直接使用 <skill>SkillName</skill> 或 <session>SessionID</session>。",
  );
  expect(screen.queryByRole("heading", { name: "Prompt 状态机" })).not.toBeInTheDocument();
  expect(screen.queryByText("链路加载中…")).not.toBeInTheDocument();
  expect(screen.getByLabelText("本轮会话预览")).toHaveTextContent("当前待处理 150 条");
  expect(screen.getByLabelText("本轮会话预览")).toHaveTextContent("本轮后剩余 50 条");
  fireEvent.click(screen.getByRole("button", { name: "立即进化" }));
  await waitFor(() => expect(api).toHaveBeenCalledWith(
    "/api/skill-evolution/trigger",
    expect.objectContaining({ method: "POST", body: "{}" }),
  ));
  await waitFor(() => {
    expect(api).toHaveBeenCalledWith("/api/skill-evolution/prompts/judge");
  });
});

it("shows concurrent evidence branches and a required validation join", async () => {
  const stage = (id: string, label: string, extra = {}) => ({
    id, label, kind: "llm", prompt_id: id, description: `${label}说明`, ...extra,
  });
  vi.mocked(api).mockImplementation(async (path: string) => {
    if (path === "/api/skill-evolution/pipeline") {
      return {
        nodes: [
          { id: "group", label: "按技能分组", kind: "logic" },
          stage("evolve_skill", "改进技能", {
            conditional: true, parallel_group: "evidence_generation", branch: "skill",
          }),
          stage("create_skill", "新建技能", {
            conditional: true, parallel_group: "evidence_generation", branch: "skill",
          }),
          stage("merge", "冲突合并", { conditional: true }),
          stage("dataset_synthesis", "测试集生成", {
            parallel_group: "evidence_generation", branch: "dataset",
          }),
          { id: "validate", label: "真回放校验", kind: "gate", join: "all" },
        ],
        edges: [
          { from: "group", to: "evolve_skill" },
          { from: "group", to: "create_skill" },
          { from: "group", to: "dataset_synthesis" },
          { from: "evolve_skill", to: "merge" },
          { from: "create_skill", to: "merge" },
          ...["evolve_skill", "create_skill", "merge", "dataset_synthesis"].map((from) => ({
            from, to: "validate",
          })),
        ],
      };
    }
    if (path === "/api/skill-evolution/prompts") return { prompts: [] };
    if (path === "/api/skill-evolution/session-samples?limit=50") return { sessions: [] };
    if (path === "/api/skill-evolution/settings") return {};
    if (path === "/api/skill-evolution/prompts/dataset_synthesis") {
      return {
        id: "dataset_synthesis", label: "测试集生成", default_prompt: "Evidence only",
        effective_prompt: "Evidence only", temperature: 0.3, max_tokens: 16384,
      };
    }
    throw new Error(`unexpected request: ${path}`);
  });

  render(<PromptStudioView active user={{ id: "admin", role: "admin" }} />);
  const parallel = await screen.findByRole("group", { name: "技能进化与测试集并行" });
  expect(within(parallel).getByRole("button", { name: /改进技能/ })).toBeVisible();
  expect(within(parallel).getByRole("button", { name: /新建技能/ })).toBeVisible();
  const dataset = within(parallel).getByRole("button", { name: /测试集生成/ });
  expect(within(dataset).queryByText("条件")).not.toBeInTheDocument();
  expect(within(screen.getByRole("button", { name: /冲突合并/ })).getByText("条件")).toBeVisible();
  const validation = screen.getByRole("button", { name: /真回放校验/ });
  expect(within(validation).getByText("汇合")).toBeVisible();
  expect(within(validation).queryByText("条件")).not.toBeInTheDocument();
  expect(screen.queryByText("并行分支")).not.toBeInTheDocument();
  fireEvent.click(dataset);
  expect(await screen.findByDisplayValue("Evidence only")).toBeVisible();
});

it("switches the Prompt Studio page to English and back", async () => {
  vi.mocked(api).mockImplementation(async (path) => {
    if (path === "/api/skill-evolution/pipeline") {
      return {
        nodes: [
          { id: "ingest", label: "会话入队 Ingest", kind: "io", description: "会话经 /ingest_session 进入合并分析。" },
          { id: "evolve_skill", label: "改进技能 Evolve", kind: "llm", prompt_id: "evolve_skill", conditional: true, description: "基于会话证据改进已有技能。" },
        ],
        edges: [{ from: "ingest", to: "evolve_skill" }],
      };
    }
    if (path === "/api/skill-evolution/prompts") return { prompts: [{ id: "evolve_skill", label: "改进技能 Evolve" }] };
    if (path === "/api/skill-evolution/session-samples?limit=50") return { sessions: [] };
    if (path === "/api/skill-evolution/settings") return { revision: 1, evolve: {}, validation: {} };
    if (path === "/api/skill-evolution/prompts/evolve_skill") {
      return {
        id: "evolve_skill", label: "改进技能 Evolve", default_prompt: "prompt", effective_prompt: "prompt",
        temperature: 0.3, max_tokens: 16384, active_version: 1, versions: [{ version: 1, name: "v1", body: "prompt" }],
      };
    }
    throw new Error(`unexpected request: ${path}`);
  });

  render(<PromptStudioView active centralizedSettings user={{ id: "admin", role: "admin" }} />);
  expect(await screen.findByRole("heading", { name: "Skills 自进化链路" })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "EN" }));
  expect(await screen.findByRole("heading", { name: "Skills evolution chain" })).toBeVisible();
  expect(screen.getByText("Evolve Skill", { selector: ".ps-node-title" })).toBeVisible();
  expect(screen.getByText("Ingest", { selector: ".ps-node-title" })).toBeVisible();
  expect(screen.getByText("Conditional", { selector: ".ps-mini" })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "中文" }));
  expect(await screen.findByRole("heading", { name: "Skills 自进化链路" })).toBeVisible();
  expect(screen.getByText("改进技能 Evolve", { selector: ".ps-node-title" })).toBeVisible();
});
