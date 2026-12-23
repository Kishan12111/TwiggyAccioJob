// What: Thin typed API + SSE client for Twiggy Genie backend.
// Why: Uses fetch + Authorization Bearer header (never query-string tokens) for both REST and SSE.
// Invariants: All backend money fields end in _paise and are formatted only at display time.

export const API_BASE = (
  process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000"
).replace(/\/$/, "");

export interface UserProfile {
  user_id: string;
  email: string | null;
  diet: "veg" | "jain" | "eggetarian" | "nonveg";
  allergens: string[];
  city: string;
  address: string;
  budget_paise: number;
  budget_rupees: number;
}

export interface CartItem {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price_paise: number;
  line_total_paise: number;
}

export interface Cart {
  restaurant_id: string | null;
  restaurant_name: string | null;
  items: CartItem[];
  subtotal_paise: number;
  delivery_fee_paise: number;
  taxes_paise: number;
  total_paise: number;
  eta_minutes: number;
  version: number;
}

export interface Order {
  order_id: string;
  restaurant_id: string;
  restaurant_name: string;
  status: string;
  status_history: { status: string; at: string }[];
  eta_minutes: number;
  total_paise: number;
  placed_at: string;
  items: CartItem[];
}

export interface ToolTrace {
  name: string;
  args: Record<string, unknown>;
  is_error?: boolean;
  result?: unknown;
}

export interface Suggestions {
  meal_slot: string;
  ist_time: string;
  weather_note: string | null;
  temp_c: number | null;
  recommended_cuisines: string[];
  usual_order: {
    restaurant_name: string;
    items: string[];
    total_paise: number;
  } | null;
  quick_prompts: string[];
}

export function formatINR(paise: number): string {
  const rupees = paise / 100;
  return `₹${Number.isInteger(rupees) ? rupees : rupees.toFixed(2)}`;
}

export async function apiFetch<T>(
  path: string,
  token: string | null,
  options: RequestInit = {}
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(`${API_BASE}${path}`, { ...options, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg =
      data?.error?.message || data?.detail || `Request failed (${res.status})`;
    throw new Error(msg);
  }
  return data as T;
}

export async function streamSSE(
  path: string,
  token: string,
  options: RequestInit,
  onEvent: (evt: Record<string, unknown>) => void
): Promise<void> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      ...(options.headers as Record<string, string> | undefined),
    },
  });
  if (!res.ok || !res.body) {
    const errText = await res.text().catch(() => "");
    throw new Error(errText || `Stream failed (${res.status})`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const parts = buf.split("\n\n");
    buf = parts.pop() || "";
    for (const part of parts) {
      const line = part.trim();
      if (!line.startsWith("data:")) continue;
      const raw = line.slice(5).trim();
      if (!raw) continue;
      try {
        onEvent(JSON.parse(raw));
      } catch {
        // Ignore malformed chunk.
      }
    }
  }
}
