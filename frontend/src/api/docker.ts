import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface DockerService {
  name: string;
  service: string;
  status: string;
}

export interface DockerLogsResult {
  container: string;
  logs: string;
}

export function useDockerServicesQuery() {
  return useQuery<DockerService[]>({
    queryKey: ["docker-services"],
    queryFn: () => apiFetch<DockerService[]>("/api/docker/services"),
    refetchInterval: 15_000,
    staleTime: 5_000,
  });
}

export function useDockerLogsQuery(container: string | null, tail = 200) {
  return useQuery<DockerLogsResult>({
    queryKey: ["docker-logs", container, tail],
    queryFn: () =>
      apiFetch<DockerLogsResult>(
        `/api/docker/logs?container=${encodeURIComponent(container ?? "")}&tail=${tail}`
      ),
    enabled: container !== null,
    refetchInterval: 3_000,
    staleTime: 1_000,
  });
}
