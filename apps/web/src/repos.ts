import type { RepoWithJob } from "./api";

export function isActive({ latest_job: job }: RepoWithJob): boolean {
  return job?.status === "queued" || job?.status === "running";
}

// The open repo lives in the address, so a page can be bookmarked and the back button works.
export const repoHref = (id: string) => `#/repos/${id}`;
export const repoFromHash = (hash: string) => /^#\/repos\/([\w-]+)$/.exec(hash)?.[1] ?? null;
