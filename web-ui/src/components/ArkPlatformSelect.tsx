export const arkBaseUrls = {
  volcengine: "https://ark.cn-beijing.volces.com/api/v3",
  byteplus: "https://ark.ap-southeast.bytepluses.com/api/v3",
};
export type Platform = keyof typeof arkBaseUrls | "custom" | "";

export function platformForUrl(url: string): Platform {
  const normalized = url.trim().replace(/\/+$/, "");
  if (normalized === arkBaseUrls.volcengine) return "volcengine";
  if (normalized === arkBaseUrls.byteplus) return "byteplus";
  return normalized ? "custom" : "";
}

export function ArkPlatformSelect({ label, value, onChange, disabled, custom }: {
  label: string; value: Platform; onChange: (value: Platform) => void; disabled?: boolean; custom?: boolean;
}) {
  return <label className="block text-xs font-medium">{label}
    <select required disabled={disabled} value={value} onChange={e => onChange(e.target.value as Platform)}
      className="mt-1 block w-full rounded-md border bg-background px-3 py-2 text-sm">
      <option value="" disabled>请选择平台</option>
      <option value="volcengine">火山方舟（北京）</option>
      <option value="byteplus">BytePlus ModelArk（新加坡）</option>
      {custom && <option value="custom">其他兼容地址</option>}
    </select>
  </label>;
}
