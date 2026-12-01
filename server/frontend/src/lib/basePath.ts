/** 앱이 놓인 경로를 끝 `/` 없는 모양으로 맞춘다. 루트(`/`)·빈 값은 빈 문자열. */
export const normalizeBasePath = (raw: string | undefined): string => {
  const trimmed = (raw ?? "").trim().replace(/^\/+|\/+$/g, "");
  return trimmed ? `/${trimmed}` : "";
};

/** 빌드 때 정한 앱 경로(`vite.config.ts` base, 예: `/dongguk`). Vite 밖(시험)에서는 루트. */
export const appBasePath = normalizeBasePath(
  (import.meta as ImportMeta & { env?: { BASE_URL?: string } }).env?.BASE_URL,
);

/** 같은 origin의 절대 경로(`/api/...`) 앞에 앱 경로를 붙인다. */
export const withBasePath = (path: string, basePath: string = appBasePath): string =>
  basePath + (path.startsWith("/") ? path : `/${path}`);
