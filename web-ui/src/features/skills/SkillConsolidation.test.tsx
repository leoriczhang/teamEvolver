// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import SkillConsolidation from "./SkillConsolidation";

const { api } = vi.hoisted(() => ({ api:vi.fn() }));
vi.mock("@/api/client",()=>({api,getActiveTenantId:()=>"video-studio"}));
afterEach(()=>{cleanup();sessionStorage.clear();vi.resetAllMocks();});
const rows=[{name:"compose",version:1,revision:2},{name:"post",version:3,revision:1}];
const job={job_id:"routing:1",target:"delivery",sources:["compose","post"],connection_id:"a2v",
  created_at:"2026-12-19T13:35:00Z",worker_status:"running"};
function server(options:{jobs?:object[];teamOnly?:boolean;empty?:boolean}={}) {
  const jobs=options.jobs||[];
  api.mockImplementation(async(path:string, init?:RequestInit)=>{
    if(path.includes("/jobs?"))return {jobs,has_more:false};
    if(init?.method==="POST"){jobs.unshift(job);return {job_id:job.job_id};}
    const native=path.includes("connection_id=a2v");
    return {fingerprint:"cat",can_create_target:native,connections:options.teamOnly?[]:[{id:"a2v",name:"Anything2Video"}],
      entries:!options.empty && (options.teamOnly||native)?rows:[]};
  });
}

it("explains the empty catalog",async()=>{
  server({teamOnly:true,empty:true});render(<SkillConsolidation onReady={vi.fn()}/>);
  fireEvent.click(screen.getByText("归并 Skill"));
  expect(await screen.findByText(/团队库没有可参与归并的 Skill/)).toBeTruthy();
  expect(screen.queryByText("生成归并候选")).toBeNull();
});

it("only offers supported destination modes",async()=>{
  server({teamOnly:true});render(<SkillConsolidation onReady={vi.fn()}/>);
  fireEvent.click(screen.getByText("归并 Skill"));
  expect(await screen.findByLabelText("主 Skill 名称")).toBeTruthy();
  expect(screen.queryByText(/使用全新名称/)).toBeNull();
});

it("restores an unfinished form and fetches durable history after leaving",async()=>{
  server();const onReady=vi.fn();const view=render(<SkillConsolidation onReady={onReady}/>);
  fireEvent.click(screen.getByText("归并 Skill"));
  fireEvent.click(await screen.findByText("＋ 使用全新名称"));
  fireEvent.change(screen.getByLabelText("新名称"),{target:{value:"delivery"}});
  fireEvent.click(screen.getByLabelText(/compose · 线上/));fireEvent.click(screen.getByLabelText(/post · 线上/));
  fireEvent.change(screen.getByLabelText("归并理由"),{target:{value:"统一交付"}});
  view.unmount();const returned=render(<SkillConsolidation onReady={onReady}/>);
  expect((await screen.findByLabelText("新名称") as HTMLInputElement).value).toBe("delivery");
  fireEvent.click(screen.getByText("生成归并候选"));
  expect(await screen.findByText("生成中")).toBeTruthy();
  expect(api.mock.calls.find(([,init])=>init?.method==="POST")?.[0]).toContain("connection_id=a2v");
  returned.unmount();sessionStorage.clear();
  server({jobs:[{...job,worker_status:"succeeded",outcome:"candidate",candidate_id:"c",candidate_status:"open"},
    {...job,job_id:"routing:2",worker_status:"failed",error_code:"retries_exhausted"}]});
  render(<SkillConsolidation onReady={onReady}/>);
  fireEvent.click(await screen.findByText("查看候选"));expect(onReady).toHaveBeenCalledWith("c");
  expect(screen.getByText("生成失败")).toBeTruthy();expect(screen.getByText("更改主 Skill 名称")).toBeTruthy();
});

it("keeps the server response error and draft visible without another post",async()=>{
  server(); const original=api.getMockImplementation()!;
  api.mockImplementation((p,i)=>i?.method==="POST"?Promise.reject(new Error("已有归并任务正在处理")):original(p,i));
  render(<SkillConsolidation onReady={vi.fn()}/>);
  fireEvent.click(screen.getByText("归并 Skill"));
  fireEvent.change(await screen.findByLabelText("主 Skill 名称"),{target:{value:"compose"}});
  fireEvent.click(screen.getByLabelText(/post · 线上/));fireEvent.change(screen.getByLabelText("归并理由"),{target:{value:"交付"}});
  fireEvent.click(screen.getByText("生成归并候选"));await waitFor(()=>expect(screen.getByRole("alert").textContent).toContain("已有归并任务"));
  expect((screen.getByLabelText("主 Skill 名称") as HTMLSelectElement).value).toBe("compose");
});
