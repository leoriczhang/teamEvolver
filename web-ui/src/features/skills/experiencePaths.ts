import type { Candidate } from "./api/client";

export const EXPERIENCE_PREFIX = "references/experience/";

export function isExperiencePath(path: string): boolean {
  return path.toLowerCase().startsWith(EXPERIENCE_PREFIX) && path.endsWith(".md")
    && path.split("/").every(part => part !== "" && part !== "." && part !== "..");
}

/** Review older Markdown with readable filenames; retain the stored text for editing. */
export function readableExperienceLinks(markdown: string): string {
  return markdown.replace(/([(`])(?:<)?references\/experience\/[^\s<>()`]+\.md(?=[)>`])/gi, path =>
    path.replace(/(?:%[89A-F][0-9A-F])+/gi, encoded => {
      try { return decodeURIComponent(encoded); } catch { return encoded; }
    }));
}

export function candidateExperiencePaths(candidate: Candidate): string[] {
  const paths = candidate.bundle_diff?.files
    ?.filter(file => file.status !== "unchanged" && file.status !== "deleted").map(file => file.path)
    ?? candidate.changed_paths ?? candidate.static_validation?.changed_files ?? [];
  return paths.filter(isExperiencePath);
}
