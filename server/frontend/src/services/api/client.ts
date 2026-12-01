import { withBasePath } from "@/lib/basePath";
import { expireSession, getStoredToken } from "@/services/auth/session";

const apiBaseUrl =
  (import.meta as ImportMeta & { env?: { VITE_API_BASE_URL?: string } }).env
    ?.VITE_API_BASE_URL ?? "";

type RequestOptions = RequestInit & {
  params?: Record<string, string | number | boolean | undefined>;
  includeAuth?: boolean;
};

export class HttpError extends Error {
  readonly status: number;
  readonly code?: string;
  /** 오류 응답 본문(JSON). 코드 외 값이 필요한 호출자만 읽는다. */
  readonly payload?: unknown;

  constructor(message: string, status: number, code?: string, payload?: unknown) {
    super(message);
    this.name = "HttpError";
    this.status = status;
    this.code = code;
    this.payload = payload;
  }
}

export const buildApiUrl = (
  path: string,
  params?: RequestOptions["params"],
) => {
  const url = new URL(path, apiBaseUrl || window.location.origin);

  Object.entries(params ?? {}).forEach(([key, value]) => {
    if (value !== undefined) {
      url.searchParams.set(key, String(value));
    }
  });

  // 같은 origin 배포는 앱 경로(/dongguk 등) 아래의 /api로 보낸다. 별도 API origin은 그대로.
  return apiBaseUrl ? url.toString() : withBasePath(url.pathname) + url.search;
};

const getRequestHeaders = (
  headers: HeadersInit | undefined,
  includeAuth: boolean,
): Headers => {
  const requestHeaders = new Headers(headers);

  if (includeAuth) {
    const token = window.localStorage.getItem("token");
    if (token) {
      requestHeaders.set("Authorization", "Bearer " + token);
    }
  }

  return requestHeaders;
};

const getErrorMessage = async (
  response: Response,
  method: string,
  path: string,
): Promise<HttpError> => {
  let message = method + " " + path + " failed: " + response.status;
  let code: string | undefined;
  let body: unknown;

  try {
    const payload: unknown = await response.json();
    body = payload;
    if (
      payload &&
      typeof payload === "object" &&
      "code" in payload &&
      typeof payload.code === "string"
    )
      code = payload.code;
    if (
      payload &&
      typeof payload === "object" &&
      "message" in payload &&
      typeof payload.message === "string"
    ) {
      message = payload.message;
    }
  } catch {
    // Keep the status-based message when the server did not return JSON.
  }

  return new HttpError(message, response.status, code, body);
};

const request = async <T>(
  method: string,
  path: string,
  options: RequestOptions = {},
  body?: unknown,
): Promise<T> => {
  const { params, includeAuth = true, headers, ...requestInit } = options;

  const requestHeaders = getRequestHeaders(headers, includeAuth);
  const requestToken = includeAuth ? getStoredToken() : null;
  const fetchInit: RequestInit = {
    ...requestInit,
    method,
    headers: requestHeaders,
  };

  if (body !== undefined) {
    requestHeaders.set("Content-Type", "application/json");
    fetchInit.body = JSON.stringify(body);
  }

  const response = await fetch(buildApiUrl(path, params), fetchInit);
  if (!response.ok) {
    if (
      response.status === 401 &&
      requestToken &&
      requestToken === getStoredToken()
    )
      expireSession();
    throw await getErrorMessage(response, method, path);
  }

  return response.json() as Promise<T>;
};

export const httpClient = {
  get<T>(path: string, options: RequestOptions = {}): Promise<T> {
    return request<T>("GET", path, options);
  },

  post<T>(
    path: string,
    body: unknown,
    options: RequestOptions = {},
  ): Promise<T> {
    return request<T>("POST", path, options, body);
  },

  patch<T>(
    path: string,
    body: unknown,
    options: RequestOptions = {},
  ): Promise<T> {
    return request<T>("PATCH", path, options, body);
  },

  /** body가 undefined면 본문·Content-Type 없이 보낸다. */
  put<T>(
    path: string,
    body?: unknown,
    options: RequestOptions = {},
  ): Promise<T> {
    return request<T>("PUT", path, options, body);
  },

  /** 본문(JSON)을 보낼 수 있다. 응답도 JSON이다. */
  delete<T>(
    path: string,
    body?: unknown,
    options: RequestOptions = {},
  ): Promise<T> {
    return request<T>("DELETE", path, options, body);
  },
};
