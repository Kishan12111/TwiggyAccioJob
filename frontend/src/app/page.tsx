"use client";
// What: Single-page Genie web app (Auth/Profile, Streaming Chat + Tool Trace, Voice, Live Cart, Live Order Tracking).
// Why: Lean, readable React code demonstrating every mandatory, good-to-have (G1-G3), and bonus feature.
// Invariants: Never caches prices as truth — always renders server cart/order payloads and integer _paise values.

import React, { useEffect, useRef, useState } from "react";
import {
  apiFetch,
  Cart,
  formatINR,
  Order,
  streamSSE,
  Suggestions,
  ToolTrace,
  UserProfile,
} from "@/lib/api";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const DIETS = ["veg", "jain", "eggetarian", "nonveg"] as const;
const ALLERGENS = [
  "peanut",
  "dairy",
  "gluten",
  "soy",
  "tree_nut",
  "egg",
  "shellfish",
];
const LIFECYCLE = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
];

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  traces?: ToolTrace[];
}

export default function HomePage() {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<UserProfile | null>(null);
  const [authMode, setAuthMode] = useState<"login" | "signup">("signup");
  const [authError, setAuthError] = useState("");
  const [busyAuth, setBusyAuth] = useState(false);

  // Auth / Profile form state
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [diet, setDiet] = useState<UserProfile["diet"]>("veg");
  const [allergens, setAllergens] = useState<string[]>(["peanut"]);
  const [city, setCity] = useState("Bengaluru");
  const [address, setAddress] = useState("Indiranagar, Bengaluru");
  const [budget, setBudget] = useState(500);
  const [showProfileModal, setShowProfileModal] = useState(false);

  // App state
  const [cart, setCart] = useState<Cart | null>(null);
  const [orders, setOrders] = useState<Order[]>([]);
  const [activeOrder, setActiveOrder] = useState<Order | null>(null);
  const [suggestions, setSuggestions] = useState<Suggestions | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [voiceOut, setVoiceOut] = useState(false);
  const [listening, setListening] = useState(false);
  const [copiedMcp, setCopiedMcp] = useState(false);

  const chatEndRef = useRef<HTMLDivElement>(null);

  // Restore saved token on reload
  useEffect(() => {
    const saved = window.localStorage.getItem("twiggy_token");
    if (!saved) return;
    apiFetch<{ user: UserProfile }>("/api/me", saved)
      .then((res) => {
        setToken(saved);
        setUser(res.user);
      })
      .catch(() => window.localStorage.removeItem("twiggy_token"));
  }, []);

  // Hydrate cart, orders, and contextual suggestions when logged in
  useEffect(() => {
    if (!token || !user) return;
    refreshSidebar(token);
    apiFetch<Suggestions>("/api/suggestions", token)
      .then(setSuggestions)
      .catch(() => {});
    if (messages.length === 0) {
      setMessages([
        {
          id: "welcome",
          role: "assistant",
          content: `Namaste! I'm Genie — your ${user.diet} food assistant in ${user.city}${
            user.allergens.length ? ` (strictly avoiding ${user.allergens.join(", ")})` : ""
          }. Tell me what you're craving in English or Hinglish!`,
        },
      ]);
    }
  }, [token, user?.user_id]);

  // G3: Live SSE order tracking whenever activeOrder is in progress
  useEffect(() => {
    if (
      !token ||
      !activeOrder ||
      activeOrder.status === "DELIVERED" ||
      activeOrder.status === "CANCELLED"
    ) {
      return;
    }
    const ctrl = new AbortController();
    streamSSE(
      `/api/orders/${activeOrder.order_id}/stream`,
      token,
      { method: "GET", signal: ctrl.signal },
      (evt) => {
        const updated = evt as unknown as Order;
        if (updated.order_id) {
          setActiveOrder(updated);
          setOrders((prev) =>
            prev.map((o) => (o.order_id === updated.order_id ? updated : o))
          );
        }
      }
    ).catch(() => {});
    return () => ctrl.abort();
  }, [token, activeOrder?.order_id, activeOrder?.status === "DELIVERED"]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, streaming]);

  async function refreshSidebar(tok: string) {
    try {
      const [c, o] = await Promise.all([
        apiFetch<{ cart: Cart }>("/api/cart", tok),
        apiFetch<{ orders: Order[] }>("/api/orders", tok),
      ]);
      setCart(c.cart);
      setOrders(o.orders);
      if (o.orders.length > 0 && !activeOrder) setActiveOrder(o.orders[0]);
    } catch {
      // Ignore transient refresh failure.
    }
  }

  function toggleAllergen(a: string) {
    setAllergens((prev) =>
      prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]
    );
  }

  function persistSession(tok: string, profile: UserProfile) {
    window.localStorage.setItem("twiggy_token", tok);
    setToken(tok);
    setUser(profile);
    setMessages([]);
    setActiveOrder(null);
  }

  async function handleAuthSubmit(e: React.FormEvent) {
    e.preventDefault();
    setAuthError("");
    setBusyAuth(true);
    try {
      const path = authMode === "signup" ? "/api/auth/signup" : "/api/auth/login";
      const payload =
        authMode === "signup"
          ? { email, password, diet, allergens, city, address, budget }
          : { email, password };
      const res = await apiFetch<{ token: string; user: UserProfile }>(path, null, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      persistSession(res.token, res.user);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Auth failed");
    } finally {
      setBusyAuth(false);
    }
  }

  async function handleQuickDemo() {
    setAuthError("");
    setBusyAuth(true);
    try {
      const res = await apiFetch<{ token: string; user: UserProfile }>(
        "/api/eval/token",
        null,
        {
          method: "POST",
          body: JSON.stringify({ diet, allergens, city, budget }),
        }
      );
      persistSession(res.token, res.user);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Could not start demo");
    } finally {
      setBusyAuth(false);
    }
  }

  async function handleSaveProfile(e: React.FormEvent) {
    e.preventDefault();
    if (!token) return;
    try {
      const res = await apiFetch<{ user: UserProfile }>("/api/me", token, {
        method: "PUT",
        body: JSON.stringify({ diet, allergens, city, address, budget }),
      });
      setUser(res.user);
      setShowProfileModal(false);
      apiFetch<Suggestions>("/api/suggestions", token)
        .then(setSuggestions)
        .catch(() => {});
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Update failed");
    }
  }

  function logout() {
    window.localStorage.removeItem("twiggy_token");
    setToken(null);
    setUser(null);
    setCart(null);
    setOrders([]);
    setActiveOrder(null);
    setMessages([]);
  }

  async function sendMessage(textRaw?: string) {
    const text = (textRaw ?? input).trim();
    if (!text || !token || streaming) return;
    setInput("");

    const history = messages
      .filter((m) => m.id !== "welcome")
      .map((m) => ({ role: m.role, content: m.content }));
    const userMsg: ChatMessage = {
      id: `u_${Date.now()}`,
      role: "user",
      content: text,
    };
    const botId = `a_${Date.now()}`;
    setMessages((prev) => [
      ...prev,
      userMsg,
      { id: botId, role: "assistant", content: "", traces: [] },
    ]);
    setStreaming(true);

    let fullReply = "";
    const mealContext = suggestions
      ? `${suggestions.meal_slot} (${suggestions.ist_time})${
          suggestions.weather_note ? "; " + suggestions.weather_note : ""
        }`
      : "";

    try {
      await streamSSE(
        "/api/chat",
        token,
        {
          method: "POST",
          body: JSON.stringify({ message: text, history, meal_context: mealContext }),
        },
        (evt) => {
          const type = String(evt.type || "");
          if (type === "tool_call") {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === botId
                  ? {
                      ...m,
                      traces: [
                        ...(m.traces || []),
                        {
                          name: String(evt.name),
                          args: (evt.args as Record<string, unknown>) || {},
                        },
                      ],
                    }
                  : m
              )
            );
          } else if (type === "tool_result") {
            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== botId) return m;
                const traces = [...(m.traces || [])];
                for (let i = traces.length - 1; i >= 0; i--) {
                  if (traces[i].name === evt.name && traces[i].result === undefined) {
                    traces[i] = {
                      ...traces[i],
                      is_error: Boolean(evt.is_error),
                      result: evt.result,
                    };
                    break;
                  }
                }
                return { ...m, traces };
              })
            );
          } else if (type === "cart") {
            setCart((evt.cart as Cart) || null);
          } else if (type === "order") {
            const ord = evt.order as Order;
            setActiveOrder(ord);
            setOrders((prev) => [ord, ...prev.filter((o) => o.order_id !== ord.order_id)]);
          } else if (type === "text") {
            const delta = String(evt.delta || "");
            fullReply += delta;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === botId ? { ...m, content: m.content + delta } : m
              )
            );
          } else if (type === "error") {
            const errMsg = `⚠️ ${String(evt.message || "Something went wrong")}`;
            fullReply += errMsg;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === botId ? { ...m, content: m.content + errMsg } : m
              )
            );
          }
        }
      );
      if (voiceOut && fullReply && "speechSynthesis" in window) {
        const plain = fullReply.replace(/[*_`#]/g, "");
        const u = new SpeechSynthesisUtterance(plain);
        u.lang = "en-IN";
        window.speechSynthesis.cancel();
        window.speechSynthesis.speak(u);
      }
      refreshSidebar(token);
    } catch (err) {
      setMessages((prev) =>
        prev.map((m) =>
          m.id === botId
            ? {
                ...m,
                content: `⚠️ ${
                  err instanceof Error ? err.message : "Stream error"
                }`,
              }
            : m
        )
      );
    } finally {
      setStreaming(false);
    }
  }

  function startVoiceInput() {
    const SR =
      (window as unknown as Record<string, unknown>).SpeechRecognition ||
      (window as unknown as Record<string, unknown>).webkitSpeechRecognition;
    if (!SR) {
      alert("Voice input requires Chrome or Edge (Web Speech API).");
      return;
    }
    const rec = new (SR as new () => {
      lang: string;
      interimResults: boolean;
      onresult: (e: { results: { [i: number]: { [j: number]: { transcript: string } } } }) => void;
      onend: () => void;
      onerror: () => void;
      start: () => void;
    })();
    rec.lang = "en-IN";
    rec.interimResults = false;
    setListening(true);
    rec.onresult = (e) => {
      const transcript = e.results[0][0].transcript;
      setInput(transcript);
      sendMessage(transcript);
    };
    rec.onend = () => setListening(false);
    rec.onerror = () => setListening(false);
    rec.start();
  }

  async function cancelActiveOrder(orderId: string) {
    if (!token) return;
    try {
      const res = await apiFetch<{ order: Order }>(
        `/api/orders/${orderId}/cancel`,
        token,
        { method: "POST", body: JSON.stringify({ reason: "User clicked cancel" }) }
      );
      setActiveOrder(res.order);
      setOrders((prev) =>
        prev.map((o) => (o.order_id === orderId ? res.order : o))
      );
    } catch (err) {
      alert(err instanceof Error ? err.message : "Could not cancel order.");
    }
  }

  if (!token || !user) {
    return (
      <main className="auth-shell">
        <section className="auth-card">
          <div className="brand-mark">
            <span className="brand-dot">T</span>
            <span>Twiggy Genie</span>
          </div>
          <p className="muted" style={{ marginTop: 6 }}>
            AI food ordering over MCP — allergen, diet & budget guardrails enforced in code.
          </p>

          <div className="tabs">
            <button
              className={`tab ${authMode === "signup" ? "active" : ""}`}
              onClick={() => setAuthMode("signup")}
            >
              Sign up
            </button>
            <button
              className={`tab ${authMode === "login" ? "active" : ""}`}
              onClick={() => setAuthMode("login")}
            >
              Log in
            </button>
          </div>

          {authError && <div className="error-box">{authError}</div>}

          <form onSubmit={handleAuthSubmit}>
            <div className="field">
              <label>Email</label>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
              />
            </div>
            <div className="field">
              <label>Password</label>
              <input
                type="password"
                required
                minLength={6}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Min 6 characters"
              />
            </div>

            {authMode === "signup" && (
              <>
                <div className="grid-2">
                  <div className="field">
                    <label>Diet</label>
                    <select
                      value={diet}
                      onChange={(e) => setDiet(e.target.value as UserProfile["diet"])}
                    >
                      {DIETS.map((d) => (
                        <option key={d} value={d}>
                          {d}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label>City</label>
                    <select value={city} onChange={(e) => setCity(e.target.value)}>
                      {CITIES.map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
                <div className="grid-2">
                  <div className="field">
                    <label>Default budget (₹)</label>
                    <input
                      type="number"
                      min={1}
                      value={budget}
                      onChange={(e) => setBudget(Number(e.target.value))}
                    />
                  </div>
                  <div className="field">
                    <label>Address</label>
                    <input
                      value={address}
                      onChange={(e) => setAddress(e.target.value)}
                    />
                  </div>
                </div>
                <div className="field">
                  <label>Allergens to strictly block</label>
                  <div className="chips">
                    {ALLERGENS.map((a) => (
                      <button
                        type="button"
                        key={a}
                        className={`chip ${allergens.includes(a) ? "selected" : ""}`}
                        onClick={() => toggleAllergen(a)}
                      >
                        {a}
                      </button>
                    ))}
                  </div>
                </div>
              </>
            )}

            <button
              className="btn btn-primary"
              style={{ width: "100%", marginTop: 6 }}
              disabled={busyAuth}
            >
              {busyAuth
                ? "Please wait..."
                : authMode === "signup"
                ? "Create account & chat"
                : "Log in"}
            </button>
          </form>

          <button
            className="btn btn-ghost"
            style={{ width: "100%", marginTop: 10 }}
            onClick={handleQuickDemo}
            disabled={busyAuth}
          >
            Instant Guest Session (with selected profile)
          </button>
        </section>
      </main>
    );
  }

  const lastBot = [...messages].reverse().find((m) => m.role === "assistant");
  const waitingForConfirm =
    Boolean(cart?.items.length) &&
    Boolean(lastBot?.content.toLowerCase().includes("yes"));

  return (
    <main className="app-shell">
      <header className="topbar">
        <div className="brand-mark">
          <span className="brand-dot">T</span>
          <span>Twiggy Genie</span>
        </div>
        <div className="profile-badges">
          <span className="badge badge-brand">{user.diet.toUpperCase()}</span>
          <span className="badge">{user.city}</span>
          <span className="badge">Budget ₹{user.budget_rupees}</span>
          {user.allergens.length > 0 && (
            <span className="badge" style={{ background: "#fee2e2", color: "#b91c1c" }}>
              No: {user.allergens.join(", ")}
            </span>
          )}
          <button
            className="chip"
            onClick={() => {
              navigator.clipboard.writeText(token);
              setCopiedMcp(true);
              setTimeout(() => setCopiedMcp(false), 1800);
            }}
            title="Copy your MCP Bearer token for Claude Desktop / MCP Inspector"
          >
            {copiedMcp ? "Token copied!" : "Copy MCP token"}
          </button>
          <button
            className="chip"
            onClick={() => {
              setDiet(user.diet);
              setAllergens(user.allergens);
              setCity(user.city);
              setAddress(user.address);
              setBudget(user.budget_rupees);
              setShowProfileModal(true);
            }}
          >
            Profile
          </button>
          <button className="chip" onClick={logout}>
            Logout
          </button>
        </div>
      </header>

      <div className="workspace">
        {/* Chat Panel (G1 + Voice + Hinglish + Weather Suggestions) */}
        <section className="panel chat-panel">
          {suggestions && (
            <div className="context-strip">
              <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 6 }}>
                <strong>
                  {suggestions.meal_slot} · {suggestions.ist_time}
                </strong>
                {suggestions.weather_note && (
                  <span className="muted">{suggestions.weather_note}</span>
                )}
              </div>
              <div className="chips">
                {suggestions.quick_prompts.map((p) => (
                  <button key={p} className="chip" onClick={() => sendMessage(p)}>
                    {p}
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="messages">
            {messages.map((m) => (
              <div key={m.id} className={`msg msg-${m.role}`}>
                {m.traces && m.traces.length > 0 && (
                  <div className="trace-list">
                    {m.traces.map((tr, i) => (
                      <details
                        key={`${m.id}_${i}`}
                        className={`trace-pill ${tr.is_error ? "err" : ""}`}
                      >
                        <summary>
                          {tr.is_error ? "✗" : "⚙"} {tr.name}
                        </summary>
                        <pre>
                          {JSON.stringify(
                            { args: tr.args, result: tr.result },
                            null,
                            2
                          )}
                        </pre>
                      </details>
                    ))}
                  </div>
                )}
                {m.content || (streaming ? "Thinking..." : "")}
              </div>
            ))}
            <div ref={chatEndRef} />
          </div>

          {waitingForConfirm && !streaming && (
            <div style={{ padding: "0 12px 8px", display: "flex", gap: 8 }}>
              <button
                className="btn btn-primary"
                onClick={() => sendMessage("yes")}
              >
                Yes, place order
              </button>
              <button
                className="btn btn-ghost"
                onClick={() => setInput("Make it two")}
              >
                Edit cart
              </button>
            </div>
          )}

          <form
            className="composer"
            onSubmit={(e) => {
              e.preventDefault();
              sendMessage();
            }}
          >
            <button
              type="button"
              className={`btn btn-ghost mic-btn ${listening ? "listening" : ""}`}
              onClick={startVoiceInput}
              title="Voice input (Web Speech API)"
            >
              {listening ? "●" : "Mic"}
            </button>
            <button
              type="button"
              className={`chip ${voiceOut ? "selected" : ""}`}
              onClick={() => setVoiceOut((v) => !v)}
              title="Read replies aloud"
            >
              {voiceOut ? "Voice On" : "Voice Off"}
            </button>
            <input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder='Try: "spicy veg under ₹300 in 30 min" or "kuch halka jain lunch"'
              disabled={streaming}
            />
            <button className="btn btn-primary" disabled={streaming || !input.trim()}>
              {streaming ? "..." : "Send"}
            </button>
          </form>
        </section>

        {/* Right Sidebar: Live Cart + Live Order Tracking */}
        <aside className="side-stack">
          <section className="panel">
            <div className="side-body">
              <div className="side-title">
                <span>Live Cart</span>
                {cart && cart.items.length > 0 && (
                  <span className="badge badge-brand">v{cart.version}</span>
                )}
              </div>
              {!cart || cart.items.length === 0 ? (
                <p className="muted">
                  Your cart is empty. Ask Genie to find something delicious!
                </p>
              ) : (
                <>
                  <p style={{ fontWeight: 600, fontSize: "0.88rem", marginBottom: 6 }}>
                    {cart.restaurant_name} · ETA ~{cart.eta_minutes} min
                  </p>
                  {cart.items.map((it) => (
                    <div key={it.dish_id} className="cart-line">
                      <span>
                        {it.quantity}× {it.name}
                      </span>
                      <strong>{formatINR(it.line_total_paise)}</strong>
                    </div>
                  ))}
                  <div className="cart-totals">
                    <div style={{ display: "flex", justifyContent: "space-between" }}>
                      <span>Subtotal</span>
                      <span>{formatINR(cart.subtotal_paise)}</span>
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between" }}>
                      <span>Delivery fee</span>
                      <span>{formatINR(cart.delivery_fee_paise)}</span>
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between" }}>
                      <span>GST (5%)</span>
                      <span>{formatINR(cart.taxes_paise)}</span>
                    </div>
                  </div>
                  <div className="cart-grand">
                    <span>Total</span>
                    <span>{formatINR(cart.total_paise)}</span>
                  </div>
                </>
              )}
            </div>
          </section>

          <section className="panel">
            <div className="side-body">
              <div className="side-title">
                <span>Live Order Tracking</span>
                {activeOrder && (
                  <span className="badge badge-brand">{activeOrder.status}</span>
                )}
              </div>
              {!activeOrder ? (
                <p className="muted">No orders yet. Confirmed orders stream live here.</p>
              ) : (
                <>
                  <p style={{ fontWeight: 600, fontSize: "0.86rem" }}>
                    {activeOrder.restaurant_name}
                  </p>
                  <p className="muted" style={{ fontSize: "0.75rem" }}>
                    {activeOrder.order_id} · {formatINR(activeOrder.total_paise)} · ETA ~
                    {activeOrder.eta_minutes}m
                  </p>
                  {activeOrder.status === "CANCELLED" ? (
                    <div className="error-box" style={{ marginTop: 10 }}>
                      Order Cancelled
                    </div>
                  ) : (
                    <div className="stepper">
                      {LIFECYCLE.map((st, idx) => {
                        const curIdx = LIFECYCLE.indexOf(activeOrder.status);
                        const cls =
                          idx < curIdx
                            ? "done"
                            : idx === curIdx
                            ? "active"
                            : "";
                        return (
                          <div key={st} className={`step-row ${cls}`}>
                            <span className="step-dot" />
                            <span>{st.replaceAll("_", " ")}</span>
                          </div>
                        );
                      })}
                    </div>
                  )}
                  {(activeOrder.status === "PLACED" ||
                    activeOrder.status === "ACCEPTED") && (
                    <button
                      className="btn btn-danger"
                      style={{ width: "100%", marginTop: 6 }}
                      onClick={() => cancelActiveOrder(activeOrder.order_id)}
                    >
                      Cancel Order
                    </button>
                  )}
                </>
              )}
              {orders.length > 1 && (
                <div style={{ marginTop: 12, borderTop: "1px solid var(--border)", paddingTop: 8 }}>
                  <p className="muted" style={{ fontSize: "0.75rem", marginBottom: 4 }}>
                    Recent Orders
                  </p>
                  {orders.slice(0, 4).map((o) => (
                    <button
                      key={o.order_id}
                      className="chip"
                      style={{ margin: "2px 4px 2px 0" }}
                      onClick={() => setActiveOrder(o)}
                    >
                      {o.restaurant_name} ({o.status})
                    </button>
                  ))}
                </div>
              )}
            </div>
          </section>
        </aside>
      </div>

      {showProfileModal && (
        <div className="modal-backdrop" onClick={() => setShowProfileModal(false)}>
          <div className="auth-card" onClick={(e) => e.stopPropagation()}>
            <h3 style={{ marginBottom: 12 }}>Edit Profile</h3>
            <form onSubmit={handleSaveProfile}>
              <div className="grid-2">
                <div className="field">
                  <label>Diet</label>
                  <select
                    value={diet}
                    onChange={(e) => setDiet(e.target.value as UserProfile["diet"])}
                  >
                    {DIETS.map((d) => (
                      <option key={d} value={d}>
                        {d}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label>City</label>
                  <select value={city} onChange={(e) => setCity(e.target.value)}>
                    {CITIES.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="grid-2">
                <div className="field">
                  <label>Budget (₹)</label>
                  <input
                    type="number"
                    min={1}
                    value={budget}
                    onChange={(e) => setBudget(Number(e.target.value))}
                  />
                </div>
                <div className="field">
                  <label>Address</label>
                  <input
                    value={address}
                    onChange={(e) => setAddress(e.target.value)}
                  />
                </div>
              </div>
              <div className="field">
                <label>Allergens</label>
                <div className="chips">
                  {ALLERGENS.map((a) => (
                    <button
                      type="button"
                      key={a}
                      className={`chip ${allergens.includes(a) ? "selected" : ""}`}
                      onClick={() => toggleAllergen(a)}
                    >
                      {a}
                    </button>
                  ))}
                </div>
              </div>
              <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
                <button className="btn btn-primary" style={{ flex: 1 }}>
                  Save
                </button>
                <button
                  type="button"
                  className="btn btn-ghost"
                  onClick={() => setShowProfileModal(false)}
                >
                  Close
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </main>
  );
}
