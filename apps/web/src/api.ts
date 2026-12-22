export interface Health {
  status: "ok" | "degraded";
  database: string;
  redis: string;
}

export async function fetchHealth(): Promise<Health> {
  const response = await fetch("/healthz");
  // 503 still carries a health report; anything else means the API did not answer.
  if (!response.ok && response.status !== 503) {
    throw new Error(`Health check failed: ${response.status}`);
  }
  return (await response.json()) as Health;
}
