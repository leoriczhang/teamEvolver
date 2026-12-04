const MA_SESSION_PATTERN = /^sesn-\d{14}-[a-z0-9]+$/;

export function maSessionUrl(id?: string) {
  if (!id || !MA_SESSION_PATTERN.test(id)) return;
  return `https://console.volcengine.com/ark/region:cn-beijing/managed-agents/sessions/${id}/view`;
}
