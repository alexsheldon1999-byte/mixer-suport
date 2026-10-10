interface Env {
  UPSTREAM_API_KEY: string;
  GATEWAY_TOKEN?: string;
  UPSTREAM_BASE_URL: string;
  DEFAULT_MODEL: string;
  DEFAULT_MAX_TOKENS?: string;
}

const json = (body: unknown, init: ResponseInit = {}) =>
  new Response(JSON.stringify(body), {
    ...init,
    headers: {
      "content-type": "application/json; charset=utf-8",
      ...(init.headers || {}),
    },
  });

function bearer(request: Request): string {
  const value = request.headers.get("authorization") || "";
  return value.toLowerCase().startsWith("bearer ") ? value.slice(7).trim() : "";
}

function upstreamHeaders(request: Request, env: Env): Headers {
  const headers = new Headers();
  headers.set("authorization", `Bearer ${env.UPSTREAM_API_KEY}`);
  headers.set("x-goog-api-key", env.UPSTREAM_API_KEY);
  headers.set("content-type", request.headers.get("content-type") || "application/json");
  return headers;
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);

    if (request.method === "GET" && url.pathname === "/health") {
      return json({ status: "ok" });
    }

    if (env.GATEWAY_TOKEN && bearer(request) !== env.GATEWAY_TOKEN) {
      return json({ error: { message: "unauthorized" } }, { status: 401 });
    }

    if (request.method !== "POST" || url.pathname !== "/chat/completions") {
      return json({ error: { message: "not found" } }, { status: 404 });
    }

    let payload: Record<string, unknown>;
    try {
      payload = await request.json();
    } catch {
      return json({ error: { message: "invalid json" } }, { status: 400 });
    }

    payload.model = typeof payload.model === "string" && payload.model ? payload.model : env.DEFAULT_MODEL;
    if (payload.max_tokens === undefined && payload.max_completion_tokens === undefined) {
      payload.max_tokens = Number(env.DEFAULT_MAX_TOKENS || "1200");
    }

    const upstreamUrl = `${env.UPSTREAM_BASE_URL.replace(/\/+$/, "")}/chat/completions`;
    const response = await fetch(upstreamUrl, {
      method: "POST",
      headers: upstreamHeaders(request, env),
      body: JSON.stringify(payload),
    });

    return new Response(response.body, {
      status: response.status,
      statusText: response.statusText,
      headers: {
        "content-type": response.headers.get("content-type") || "application/json; charset=utf-8",
      },
    });
  },
};
