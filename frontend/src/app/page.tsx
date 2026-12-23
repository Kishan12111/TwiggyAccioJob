"use client";
// What: Editorial 3-column Twiggy Genie ordering workbench (profile/history rail, open chat canvas, receipt tracker).
// Why: Zero-dependency crisp UI with XSS-safe markdown formatting, local chat persistence, and DB-backed order history.
// Invariants: Always renders server-authoritative integer _paise prices and order states.

import React, { useEffect, useRef, useState } from "react";
import {
  API_BASE,
  apiFetch,
  callMcpTool,
  Cart,
  formatINR,
  GroupOrder,
  Order,
  streamSSE,
  Suggestions,
  ToolTrace,
  UserProfile,
} from "@/lib/api";
import {
  DeliveryScooterTrack,
  DishThumb,
  EmptyCartMascot,
  NewYearGarland,
  SnowOverlay,
} from "@/components/FoodArt";
import { GroupOrderView } from "@/components/GroupOrderView";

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
  role: "user" | "assistant" | "status";
  content: string;
  traces?: ToolTrace[];
  orderId?: string;
  orderStatus?: string;
}

function renderInline(line: string, keyPrefix: string): React.ReactNode[] {
  const parts = line.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return parts.map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return <strong key={`${keyPrefix}_${i}`}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code key={`${keyPrefix}_${i}`} className="code-pill">
          {part.slice(1, -1)}
        </code>
      );
    }
    return <React.Fragment key={`${keyPrefix}_${i}`}>{part}</React.Fragment>;
  });
}

function RichMessage({ text }: { text: string }) {
  // Split fenced ```code``` blocks cleanly so triple backticks never leak as stray pills.
  const segments = text.split(/(```[\s\S]*?```)/g);
  return (
    <div className="rich">
      {segments.map((seg, sIdx) => {
        if (seg.startsWith("```") && seg.endsWith("```") && seg.length >= 6) {
          const body = seg.slice(3, -3).replace(/^[a-z0-9_-]*\n/i, "").trim();
          return (
            <pre key={`code_${sIdx}`} className="rich-code">
              {body}
            </pre>
          );
        }
        return (
          <React.Fragment key={`seg_${sIdx}`}>
            {seg.split("\n").map((rawLine, idx) => {
              const line = rawLine.trim();
              if (!line) return <div key={`${sIdx}_${idx}`} style={{ height: 4 }} />;
              if (line.startsWith("⚠️")) {
                return (
                  <div key={`${sIdx}_${idx}`} className="rich-warn">
                    {renderInline(line, `w${sIdx}_${idx}`)}
                  </div>
                );
              }
              if (/^[-*]\s+/.test(line)) {
                return (
                  <div key={`${sIdx}_${idx}`} className="rich-bullet">
                    {renderInline(line.replace(/^[-*]\s+/, ""), `b${sIdx}_${idx}`)}
                  </div>
                );
              }
              return (
                <div key={`${sIdx}_${idx}`}>
                  {renderInline(line, `p${sIdx}_${idx}`)}
                </div>
              );
            })}
          </React.Fragment>
        );
      })}
    </div>
  );
}

function statusTagClass(status: string): string {
  if (status === "DELIVERED") return "state-tag ok";
  if (status === "CANCELLED") return "state-tag bad";
  return "state-tag live";
}

export default function HomePage() {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<UserProfile | null>(null);
  const [authMode, setAuthMode] = useState<"login" | "signup">("signup");
  const [authError, setAuthError] = useState("");
  const [busyAuth, setBusyAuth] = useState(false);

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [diet, setDiet] = useState<UserProfile["diet"]>("veg");
  const [allergens, setAllergens] = useState<string[]>(["peanut"]);
  const [city, setCity] = useState("Bengaluru");
  const [address, setAddress] = useState("Indiranagar, Bengaluru");
  const [budget, setBudget] = useState(500);
  const [showProfileModal, setShowProfileModal] = useState(false);

  const [cart, setCart] = useState<Cart | null>(null);
  const [orders, setOrders] = useState<Order[]>([]);
  const [activeOrder, setActiveOrder] = useState<Order | null>(null);
  const [suggestions, setSuggestions] = useState<Suggestions | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [voiceOut, setVoiceOut] = useState(false);
  const [speakingId, setSpeakingId] = useState<string | null>(null);
  const [listening, setListening] = useState(false);
  const [voiceNote, setVoiceNote] = useState("");
  const [copiedMcp, setCopiedMcp] = useState(false);
  const [snowOn, setSnowOn] = useState(true);
  const [cartBusyId, setCartBusyId] = useState<string | null>(null);
  const [cartError, setCartError] = useState("");
  const [groupShareParam, setGroupShareParam] = useState<string | null>(null);
  const [groupOrder, setGroupOrder] = useState<GroupOrder | null>(null);
  const [copiedGroup, setCopiedGroup] = useState(false);

  const chatEndRef = useRef<HTMLDivElement>(null);
  const recRef = useRef<{ stop: () => void; abort: () => void } | null>(null);
  const voicePrefixRef = useRef("");
  const seenOrderStatusesRef = useRef<Set<string>>(new Set());

  // Detect shared ?group=<token> link immediately on mount (zero login required for friends).
  useEffect(() => {
    const param = new URLSearchParams(window.location.search).get("group");
    if (param) setGroupShareParam(param);
  }, []);

  // Poll open group order inside the host modal so friend additions appear live.
  useEffect(() => {
    if (!groupOrder || groupOrder.status !== "OPEN") return;
    const timer = window.setInterval(() => {
      apiFetch<GroupOrder>(`/api/group/${groupOrder.share_token}`, null)
        .then(setGroupOrder)
        .catch(() => {});
    }, 4000);
    return () => window.clearInterval(timer);
  }, [groupOrder?.share_token, groupOrder?.status]);

  // Stop speech and recognition on unmount.
  useEffect(() => {
    return () => {
      recRef.current?.abort();
      if (typeof window !== "undefined" && "speechSynthesis" in window) {
        window.speechSynthesis.cancel();
      }
    };
  }, []);

  // Restore saved session on load.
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

  // Hydrate cart, persisted order history, suggestions, and per-user chat history.
  useEffect(() => {
    if (!token || !user) return;
    refreshSidebar(token);
    apiFetch<Suggestions>("/api/suggestions", token)
      .then(setSuggestions)
      .catch(() => {});

    const chatKey = `twiggy_chat_${user.user_id}`;
    const stored = window.localStorage.getItem(chatKey);
    if (stored) {
      try {
        const parsed = JSON.parse(stored) as ChatMessage[];
        if (Array.isArray(parsed) && parsed.length > 0) {
          for (const pm of parsed) {
            if (pm.role === "status" && pm.orderId && pm.orderStatus) {
              seenOrderStatusesRef.current.add(`${pm.orderId}:${pm.orderStatus}`);
            }
          }
          setMessages(parsed);
          return;
        }
      } catch {
        // Fallback to welcome message.
      }
    }
    setMessages([
      {
        id: "welcome",
        role: "assistant",
        content: `Ordering for **${user.city}** · **${user.diet}**${
          user.allergens.length
            ? ` · blocking **${user.allergens.join(", ")}**`
            : ""
        } · soft budget **₹${user.budget_rupees}**. Ask in English or Hinglish.`,
      },
    ]);
  }, [token, user?.user_id]);

  // Persist chat transcript per user in localStorage (survives page reload).
  useEffect(() => {
    if (!user || messages.length === 0) return;
    window.localStorage.setItem(
      `twiggy_chat_${user.user_id}`,
      JSON.stringify(messages.slice(-40))
    );
  }, [user?.user_id, messages]);

  // Live SSE tracking stream for active order.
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
          // G3: push live order status updates directly into the center chat stream.
          const key = `${updated.order_id}:${updated.status}`;
          if (
            updated.status !== "PLACED" &&
            !seenOrderStatusesRef.current.has(key)
          ) {
            seenOrderStatusesRef.current.add(key);
            const labelMap: Record<string, string> = {
              ACCEPTED: "accepted by kitchen",
              PREPARING: "being prepared hot",
              OUT_FOR_DELIVERY: "out for delivery on the way",
              DELIVERED: "delivered — enjoy your meal!",
              CANCELLED: "cancelled",
            };
            setMessages((prev) => [
              ...prev,
              {
                id: `st_${updated.order_id}_${updated.status}`,
                role: "status",
                orderId: updated.order_id,
                orderStatus: updated.status,
                content: `${updated.restaurant_name} (${updated.order_id.slice(0, 10)}) is ${
                  labelMap[updated.status] || updated.status
                }`,
              },
            ]);
          }
        }
      }
    ).catch(() => {});
    return () => ctrl.abort();
  }, [token, activeOrder?.order_id, activeOrder?.status === "DELIVERED" || activeOrder?.status === "CANCELLED"]);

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

  function clearChat() {
    if (!user) return;
    window.localStorage.removeItem(`twiggy_chat_${user.user_id}`);
    setMessages([
      {
        id: `welcome_${Date.now()}`,
        role: "assistant",
        content: `Fresh chat started for **${user.city}** (${user.diet}). Your cart and past orders are unchanged.`,
      },
    ]);
  }

  function logout() {
    stopVoiceInput(true);
    cancelSpeech();
    seenOrderStatusesRef.current.clear();
    setCartError("");
    setGroupOrder(null);
    window.localStorage.removeItem("twiggy_token");
    setToken(null);
    setUser(null);
    setCart(null);
    setOrders([]);
    setActiveOrder(null);
    setMessages([]);
    setVoiceOut(false);
    setVoiceNote("");
    setCity("Bengaluru");
    setAddress("Indiranagar, Bengaluru");
    setBudget(500);
    setDiet("veg");
    setAllergens(["peanut"]);
  }

  function cleanForSpeech(raw: string): string {
    return raw
      .replace(/https?:\/\/\S+/g, "")
      .replace(/\b(?:ord|cnf)_[a-f0-9]{8,}\b/gi, "order ID")
      .replace(/₹\s*(\d+(?:\.\d+)?)/g, "$1 rupees")
      .replace(/[*_`#⚠️]/g, "")
      .replace(/[—–]/g, ", ")
      .replace(/\n+/g, ". ")
      .replace(/\s{2,}/g, " ")
      .trim();
  }

  function splitSpeechChunks(text: string, maxLen = 180): string[] {
    const parts = text.split(/(?<=[.!?])\s+/);
    const chunks: string[] = [];
    let cur = "";
    for (const part of parts) {
      if (!part) continue;
      if (cur && cur.length + 1 + part.length > maxLen) {
        chunks.push(cur);
        cur = part;
      } else {
        cur = cur ? `${cur} ${part}` : part;
      }
    }
    if (cur) chunks.push(cur);
    return chunks.length ? chunks : [text];
  }

  function cancelSpeech() {
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    setSpeakingId(null);
  }

  function speakText(raw: string, msgId: string) {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) {
      setVoiceNote("Text-to-speech is not supported in this browser.");
      return;
    }
    const plain = cleanForSpeech(raw);
    if (!plain) return;
    const synth = window.speechSynthesis;
    synth.cancel();
    synth.resume();

    const voices = synth.getVoices();
    const preferred =
      voices.find((v) => v.lang.toLowerCase() === "en-in") ||
      voices.find((v) => v.lang.toLowerCase().startsWith("en-")) ||
      null;

    const chunks = splitSpeechChunks(plain);
    setSpeakingId(msgId);
    setVoiceNote("");

    chunks.forEach((chunk, idx) => {
      const u = new SpeechSynthesisUtterance(chunk);
      if (preferred) {
        u.voice = preferred;
        u.lang = preferred.lang;
      } else {
        u.lang = "en-US";
      }
      u.rate = 1.02;
      if (idx === chunks.length - 1) {
        u.onend = () => setSpeakingId((cur) => (cur === msgId ? null : cur));
      }
      u.onerror = (ev) => {
        setSpeakingId((cur) => (cur === msgId ? null : cur));
        if (ev?.error !== "canceled" && ev?.error !== "interrupted") {
          setVoiceNote("Browser blocked audio playback — click listen on a reply.");
        }
      };
      synth.speak(u);
    });
  }

  function toggleVoiceOut() {
    if (voiceOut) {
      setVoiceOut(false);
      cancelSpeech();
      setVoiceNote("");
      return;
    }
    if (typeof window === "undefined" || !("speechSynthesis" in window)) {
      setVoiceNote("Text-to-speech is not supported in this browser.");
      return;
    }
    setVoiceOut(true);
    const lastBot = [...messages]
      .reverse()
      .find((m) => m.role === "assistant" && m.content.trim().length > 0);
    // Speak immediately inside the click gesture so browser autoplay permits TTS.
    if (lastBot) {
      speakText(lastBot.content, lastBot.id);
    } else {
      speakText("Voice replies enabled.", "tts_cue");
    }
  }

  function stopVoiceInput(discard = false) {
    const rec = recRef.current;
    recRef.current = null;
    if (rec) {
      if (discard) rec.abort();
      else rec.stop();
    }
    setListening(false);
  }

  async function sendMessage(textRaw?: string) {
    const text = (textRaw ?? input).trim();
    if (!text || !token || streaming) return;
    if (listening) stopVoiceInput(true);
    setInput("");
    setVoiceNote("");
    setCartError("");
    // Keep synthesis unlocked during the submit gesture when TTS is active.
    if (voiceOut && typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
      window.speechSynthesis.resume();
    }

    const history = messages
      .filter((m) => (m.role === "user" || m.role === "assistant") && !m.id.startsWith("welcome"))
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
            setCartError("");
          } else if (type === "order") {
            const ord = evt.order as Order;
            setActiveOrder(ord);
            setCartError("");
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
      if (voiceOut && fullReply) {
        speakText(fullReply, botId);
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

  function toggleVoiceInput() {
    if (listening) {
      stopVoiceInput(false);
      setVoiceNote("Mic stopped — review your text and press Send.");
      return;
    }
    const SR =
      (window as unknown as Record<string, unknown>).SpeechRecognition ||
      (window as unknown as Record<string, unknown>).webkitSpeechRecognition;
    if (!SR) {
      setVoiceNote("Voice input requires Chrome or Edge (Web Speech API).");
      return;
    }
    cancelSpeech();
    setVoiceNote("");
    voicePrefixRef.current = input.trim();

    const rec = new (SR as new () => {
      lang: string;
      continuous: boolean;
      interimResults: boolean;
      onresult: (e: {
        results: ArrayLike<{
          isFinal: boolean;
          [j: number]: { transcript: string };
        }>;
      }) => void;
      onend: () => void;
      onerror: (e: { error?: string }) => void;
      start: () => void;
      stop: () => void;
      abort: () => void;
    })();
    rec.lang = "en-IN";
    rec.continuous = true;
    rec.interimResults = true;
    recRef.current = rec;
    setListening(true);

    rec.onresult = (e) => {
      if (recRef.current !== rec) return;
      let committed = "";
      let interim = "";
      for (let i = 0; i < e.results.length; i++) {
        const res = e.results[i];
        const seg = res[0]?.transcript || "";
        if (res.isFinal) committed += seg;
        else interim += seg;
      }
      const combined = [voicePrefixRef.current, committed.trim(), interim.trim()]
        .filter(Boolean)
        .join(" ")
        .replace(/\s{2,}/g, " ");
      setInput(combined);
    };
    rec.onerror = (e) => {
      if (recRef.current !== rec || e?.error === "aborted") return;
      if (e?.error === "not-allowed" || e?.error === "service-not-allowed") {
        setVoiceNote("Microphone permission denied — allow mic access in browser settings.");
      } else if (e?.error === "no-speech") {
        setVoiceNote("No speech heard — tap mic and try again.");
      } else if (e?.error) {
        setVoiceNote(`Mic error: ${e.error}`);
      }
      recRef.current = null;
      setListening(false);
    };
    rec.onend = () => {
      if (recRef.current !== rec) return;
      recRef.current = null;
      setListening(false);
    };
    try {
      rec.start();
    } catch {
      recRef.current = null;
      setListening(false);
      setVoiceNote("Could not start microphone.");
    }
  }

  async function updateCartQty(dishId: string, nextQty: number) {
    if (!token || cartBusyId) return;
    setCartError("");
    setCartBusyId(dishId);
    try {
      const res = await callMcpTool<{ cart: Cart }>(token, "add_to_cart", {
        dish_id: dishId,
        quantity: Math.max(0, Math.min(20, nextQty)),
        mode: "set",
      });
      setCart(res.cart);
    } catch (err) {
      setCartError(err instanceof Error ? err.message : "Could not update cart.");
    } finally {
      setCartBusyId(null);
    }
  }

  async function quickPreviewFromPanel() {
    if (!token || !user || !cart?.items.length || streaming) return;
    setCartError("");
    setCartBusyId("__preview__");
    try {
      const res = await callMcpTool<{
        confirmation_id: string;
        cart: Cart;
        total_paise: number;
        requires_high_value_ack: boolean;
        over_budget: boolean;
      }>(token, "preview_order", {});
      setCart(res.cart);
      const lines = [
        `**Order Preview — ${res.cart.restaurant_name}** (ETA ~${res.cart.eta_minutes} min)`,
        ...res.cart.items.map(
          (it) => `- ${it.quantity}× ${it.name} — ${formatINR(it.line_total_paise)}`
        ),
        `Subtotal ${formatINR(res.cart.subtotal_paise)} + Delivery ${formatINR(
          res.cart.delivery_fee_paise
        )} + GST ${formatINR(res.cart.taxes_paise)} = **${formatINR(
          res.cart.total_paise
        )}**`,
      ];
      const warns: string[] = [];
      if (res.requires_high_value_ack) {
        warns.push("This order exceeds ₹2,000 (high-value safety check).");
      }
      if (res.over_budget) {
        warns.push(`This exceeds your ₹${user.budget_rupees} budget.`);
      }
      if (warns.length) lines.push(`⚠️ ${warns.join(" ")}`);
      lines.push('Reply **"yes"** (or **"haan"**) to confirm and place this order.');
      setMessages((prev) => [
        ...prev,
        {
          id: `prev_${Date.now()}`,
          role: "assistant",
          content: lines.join("\n"),
          traces: [{ name: "preview_order", args: {}, result: res, is_error: false }],
        },
      ]);
    } catch (err) {
      setCartError(err instanceof Error ? err.message : "Could not preview order.");
    } finally {
      setCartBusyId(null);
    }
  }

  async function startGroupOrder() {
    if (!token) return;
    setCartError("");
    setCartBusyId("__group__");
    try {
      const res = await apiFetch<GroupOrder>("/api/group", token, {
        method: "POST",
        body: JSON.stringify({ restaurant_id: cart?.restaurant_id || null }),
      });
      setGroupOrder(res);
      setCopiedGroup(false);
    } catch (err) {
      setCartError(err instanceof Error ? err.message : "Could not create group order.");
    } finally {
      setCartBusyId(null);
    }
  }

  async function mergeGroupOrder() {
    if (!token || !groupOrder) return;
    setCartBusyId("__merge__");
    try {
      const res = await apiFetch<{ cart: Cart }>(
        `/api/group/${groupOrder.share_token}/merge`,
        token,
        { method: "POST" }
      );
      setCart(res.cart);
      setGroupOrder(null);
      setCartError("");
    } catch (err) {
      setCartError(err instanceof Error ? err.message : "Could not merge group order.");
    } finally {
      setCartBusyId(null);
    }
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

  // ── Shared Group Order View (?group=<share_token>) ──
  if (groupShareParam) {
    return <GroupOrderView shareToken={groupShareParam} />;
  }

  // ── Unauthenticated Editorial Split View ──
  if (!token || !user) {
    return (
      <main className="auth-page">
        <section className="auth-editorial">
          <div>
            <span className="wordmark">
              twiggy<span className="wordmark-dot">.</span>
            </span>
            <span className="wordmark-sub">genie / mcp</span>
          </div>

          <div>
            <h1 className="editorial-headline">
              Safe food ordering for any AI assistant.
            </h1>
            <p className="editorial-lead">
              Order over natural language in English or Hinglish — or connect
              Claude Desktop, Cursor, or MCP Inspector directly to{" "}
              <code className="code-pill">/mcp</code>. Allergens, diet laws,
              closed restaurants, and order confirmation IDs are enforced in
              deterministic Python code, never just the prompt.
            </p>
          </div>

          <div className="spec-grid">
            <div>
              <div className="spec-label">Catalog</div>
              <div className="spec-val">120 / 3,000</div>
            </div>
            <div>
              <div className="spec-label">MCP Tools</div>
              <div className="spec-val">8 typed</div>
            </div>
            <div>
              <div className="spec-label">Cities</div>
              <div className="spec-val">6 India</div>
            </div>
          </div>
        </section>

        <section className="auth-form-col">
          <div className="mode-switch">
            <button
              className={`mode-btn ${authMode === "signup" ? "active" : ""}`}
              onClick={() => setAuthMode("signup")}
            >
              Create account
            </button>
            <button
              className={`mode-btn ${authMode === "login" ? "active" : ""}`}
              onClick={() => setAuthMode("login")}
            >
              Log in
            </button>
          </div>

          {authError && <div className="alert-err">{authError}</div>}

          <form onSubmit={handleAuthSubmit}>
            <div className="row-2">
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
                  placeholder="Min 6 chars"
                />
              </div>
            </div>

            {authMode === "signup" && (
              <>
                <div className="row-2">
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
                <div className="row-2">
                  <div className="field">
                    <label>Soft budget (₹)</label>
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
                  <label>Allergens to hard-block</label>
                  <div className="tag-row">
                    {ALLERGENS.map((a) => (
                      <button
                        type="button"
                        key={a}
                        className={`tag ${allergens.includes(a) ? "selected" : ""}`}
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
                ? "Please wait…"
                : authMode === "signup"
                ? "Sign up & open Genie"
                : "Log in"}
            </button>
          </form>

          <button
            className="btn btn-line"
            style={{ width: "100%", marginTop: 8 }}
            onClick={handleQuickDemo}
            disabled={busyAuth}
          >
            Start instant guest session
          </button>
        </section>
      </main>
    );
  }

  // ── Authenticated 3-Column Workbench ──
  const lastBot = [...messages].reverse().find((m) => m.role === "assistant");
  const lastPreviewed =
    Boolean(cart?.items.length) &&
    Boolean(
      lastBot?.traces?.some((t) => t.name === "preview_order" && !t.is_error) ||
        lastBot?.content.toLowerCase().includes("reply")
    );
  const overBudget = Boolean(cart && cart.total_paise > user.budget_paise);

  return (
    <main className="workbench">
      <SnowOverlay enabled={snowOn} />
      {/* Left Rail: Brand, Profile, Persisted Order History, MCP Access */}
      <aside className="left-rail">
        <div className="rail-head">
          <span className="wordmark" style={{ fontSize: "1.4rem" }}>
            twiggy<span className="wordmark-dot">.</span>
          </span>
          <button
            className="mini-toggle"
            onClick={clearChat}
            title="Start fresh chat"
          >
            + chat
          </button>
        </div>

        <div className="rail-scroll">
          <section>
            <div className="rail-section-title">
              <span>Profile</span>
              <button
                style={{
                  background: "none",
                  border: "none",
                  cursor: "pointer",
                  color: "var(--accent)",
                  fontFamily: "var(--mono)",
                  fontSize: "0.66rem",
                }}
                onClick={() => {
                  setDiet(user.diet);
                  setAllergens(user.allergens);
                  setCity(user.city);
                  setAddress(user.address);
                  setBudget(user.budget_rupees);
                  setShowProfileModal(true);
                }}
              >
                edit
              </button>
            </div>
            <div className="profile-block">
              <div className="profile-line">
                <span>Diet</span>
                <strong>{user.diet}</strong>
              </div>
              <div className="profile-line">
                <span>City</span>
                <strong>{user.city}</strong>
              </div>
              <div className="profile-line">
                <span>Soft budget</span>
                <strong className="mono">₹{user.budget_rupees}</strong>
              </div>
              {user.email && (
                <div className="profile-line">
                  <span>Account</span>
                  <strong
                    style={{
                      fontSize: "0.72rem",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      maxWidth: 120,
                    }}
                  >
                    {user.email}
                  </strong>
                </div>
              )}
              {user.allergens.length > 0 && (
                <div className="allergen-row">
                  {user.allergens.map((a) => (
                    <span key={a} className="allergen-chip">
                      no {a}
                    </span>
                  ))}
                </div>
              )}
            </div>
          </section>

          <section>
            <div className="rail-section-title">
              <span>Order History</span>
              <span className="mono">{orders.length}</span>
            </div>
            {orders.length === 0 ? (
              <p className="empty-note" style={{ paddingTop: 2 }}>
                Confirmed orders persist here in Postgres.
              </p>
            ) : (
              orders.map((o) => (
                <button
                  key={o.order_id}
                  className={`order-list-item ${
                    activeOrder?.order_id === o.order_id ? "selected" : ""
                  }`}
                  onClick={() => setActiveOrder(o)}
                >
                  <div className="order-list-row">
                    <DishThumb name={o.items[0]?.name || o.restaurant_name} size={30} />
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div className="order-list-top">
                        <span className="truncate-txt">{o.restaurant_name}</span>
                        <span className="mono">{formatINR(o.total_paise)}</span>
                      </div>
                      <div className="order-list-sub">
                        <span>{o.status}</span>
                        <span>{o.order_id.slice(0, 10)}</span>
                      </div>
                    </div>
                  </div>
                </button>
              ))
            )}
          </section>
        </div>

        <div className="mcp-box">
          <div className="rail-section-title" style={{ marginBottom: 0 }}>
            <span>MCP Endpoint</span>
          </div>
          <div className="mcp-endpoint" title={`${API_BASE}/mcp`}>
            {API_BASE}/mcp
          </div>
          <button
            className="btn btn-line"
            style={{ width: "100%", padding: "6px 10px", fontSize: "0.76rem" }}
            onClick={() => {
              navigator.clipboard.writeText(token);
              setCopiedMcp(true);
              setTimeout(() => setCopiedMcp(false), 1800);
            }}
          >
            {copiedMcp ? "Bearer token copied" : "Copy bearer token"}
          </button>
          <div className="rail-foot-actions">
            <button
              className="btn btn-line"
              style={{ padding: "6px 8px", fontSize: "0.74rem" }}
              onClick={() => {
                setDiet(user.diet);
                setAllergens(user.allergens);
                setCity(user.city);
                setAddress(user.address);
                setBudget(user.budget_rupees);
                setShowProfileModal(true);
              }}
            >
              Settings
            </button>
            <button
              className="btn btn-line"
              style={{ padding: "6px 8px", fontSize: "0.74rem" }}
              onClick={logout}
            >
              Log out
            </button>
          </div>
        </div>
      </aside>

      {/* Center: Clean Editorial Conversation Canvas */}
      <section className="chat-main">
        <NewYearGarland />
        <header className="chat-header">
          <div className="context-meta">
            <span className="status-dot" />
            <strong style={{ fontWeight: 600 }}>
              {suggestions ? `${suggestions.meal_slot} · ${suggestions.ist_time}` : "Genie live"}
            </strong>
            <span className="ny-badge">★ Happy 2027</span>
          </div>
          <button
            type="button"
            className={`mini-toggle ${snowOn ? "snow-on" : ""}`}
            onClick={() => setSnowOn((s) => !s)}
            title="Toggle subtle New Year winter snowfall"
          >
            {snowOn ? "❄ snow on" : "snow off"}
          </button>
        </header>

        {suggestions && (
          <div className="weather-bar">
            <div className="weather-bar-text">
              <span className="temp-chip">
                {suggestions.weather_tag === "winter"
                  ? "❄"
                  : suggestions.weather_tag === "rainy"
                  ? "☂"
                  : suggestions.weather_tag === "warm"
                  ? "☀"
                  : "●"}{" "}
                {suggestions.temp_c !== null ? `${suggestions.temp_c}°C` : suggestions.meal_slot} · {user.city}
              </span>
              <span className="weather-bar-msg">
                {suggestions.weather_note || `Great time for ${suggestions.meal_slot.toLowerCase()} in ${user.city}!`}
              </span>
            </div>
            <div className="weather-bar-picks">
              <span className="mono" style={{ fontSize: "0.64rem", color: "#506d87", textTransform: "uppercase" }}>
                Best right now:
              </span>
              {suggestions.recommended_cuisines.map((c) => (
                <button
                  key={c}
                  className="weather-pick-btn"
                  disabled={streaming}
                  onClick={() =>
                    sendMessage(`Best ${c} near me under ₹${user.budget_rupees}`)
                  }
                >
                  {c} ↗
                </button>
              ))}
            </div>
          </div>
        )}

        <div className="chat-scroll">
          <div className="chat-inner">
            {messages.map((m) =>
              m.role === "status" ? (
                <div
                  key={m.id}
                  className={`status-event ${
                    m.orderStatus === "DELIVERED"
                      ? "ok"
                      : m.orderStatus === "CANCELLED"
                      ? "bad"
                      : ""
                  }`}
                >
                  <span className="status-event-dot" />
                  <span>
                    <strong>Live tracking:</strong> {m.content}
                  </span>
                </div>
              ) : m.role === "user" ? (
                <div key={m.id} className="turn-user">
                  {m.content}
                </div>
              ) : (
                <div key={m.id} className="turn-assistant">
                  <div className="turn-label">
                    <span>genie</span>
                    {m.traces && m.traces.length > 0 && (
                      <span style={{ color: "var(--muted)", fontWeight: 400 }}>
                        {m.traces.length} tool{m.traces.length > 1 ? "s" : ""}
                      </span>
                    )}
                    {m.content && (!streaming || m.id !== lastBot?.id) && (
                      <button
                        type="button"
                        className="speak-btn"
                        onClick={() =>
                          speakingId === m.id
                            ? cancelSpeech()
                            : speakText(m.content, m.id)
                        }
                        title={
                          speakingId === m.id
                            ? "Stop reading aloud"
                            : "Read this reply aloud"
                        }
                      >
                        {speakingId === m.id ? "stop" : "listen"}
                      </button>
                    )}
                  </div>
                  {m.traces && m.traces.length > 0 && (
                    <div className="trace-strip">
                      {m.traces.map((tr, i) => (
                        <details
                          key={`${m.id}_${i}`}
                          className={`trace-item ${tr.is_error ? "err" : ""}`}
                        >
                          <summary>
                            <span>{tr.is_error ? "×" : "→"}</span>
                            {tr.name}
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
                  {m.content ? (
                    <RichMessage text={m.content} />
                  ) : streaming ? (
                    <div className="loading-line">calling /mcp…</div>
                  ) : null}
                </div>
              )
            )}

            {suggestions && messages.length <= 1 && (
              <div className="starter-grid">
                {suggestions.quick_prompts.map((p) => (
                  <button
                    key={p}
                    className="starter-btn"
                    onClick={() => sendMessage(p)}
                  >
                    {p}
                  </button>
                ))}
              </div>
            )}
            <div ref={chatEndRef} />
          </div>
        </div>

        {lastPreviewed && !streaming && (
          <div className="confirm-strip">
            <span>
              {overBudget
                ? `Over ₹${user.budget_rupees} soft budget — confirm only if intentional.`
                : "Order preview is ready. Reply yes or confirm below."}
            </span>
            <div style={{ display: "flex", gap: 6 }}>
              <button
                className="btn btn-primary"
                style={{ padding: "6px 12px", fontSize: "0.78rem" }}
                onClick={() => sendMessage("yes")}
              >
                Confirm &amp; place order
              </button>
              <button
                className="btn btn-line"
                style={{ padding: "6px 10px", fontSize: "0.78rem" }}
                onClick={() => setInput("Make it two")}
              >
                Edit cart
              </button>
            </div>
          </div>
        )}

        <div className="composer-wrap">
          <form
            className="composer-bar"
            onSubmit={(e) => {
              e.preventDefault();
              sendMessage();
            }}
          >
            <button
              type="button"
              className={`mini-toggle ${listening ? "listening" : ""}`}
              onClick={toggleVoiceInput}
              title={
                listening
                  ? "Stop recording (keeps text so you can edit or send)"
                  : "Dictate message — click stop or Send when done"
              }
            >
              {listening ? "stop" : "mic"}
            </button>
            <button
              type="button"
              className={`mini-toggle ${voiceOut ? "on" : ""}`}
              onClick={toggleVoiceOut}
              title="Text-to-speech: reads Genie's replies aloud"
            >
              {speakingId ? "speaking" : voiceOut ? "tts on" : "tts"}
            </button>
            <input
              value={input}
              onChange={(e) => {
                if (voiceNote) setVoiceNote("");
                setInput(e.target.value);
              }}
              placeholder={
                listening
                  ? "Listening… speak naturally, then click stop or Send"
                  : "Ask in English or Hinglish…"
              }
              disabled={streaming}
            />
            <button
              className="btn btn-ink"
              style={{ padding: "7px 14px", fontSize: "0.8rem" }}
              disabled={streaming || !input.trim()}
            >
              {streaming ? "…" : "Send"}
            </button>
          </form>
          {(listening || voiceOut || voiceNote) && (
            <div className="voice-hint">
              {voiceNote
                ? voiceNote
                : listening
                ? "Listening… keeps transcribing until you click stop or Send."
                : "TTS on — reads replies aloud automatically (click listen on any reply anytime)."}
            </div>
          )}
        </div>
      </section>

      {/* Right Pane: Thermal-Receipt Cart + Order Status Timeline */}
      <aside className="right-pane">
        <section className="receipt">
          <div className="receipt-head">
            <span className="receipt-title">Cart</span>
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              {cart && cart.items.length > 0 && (
                <>
                  <button
                    type="button"
                    className="mini-toggle"
                    style={{ padding: "2px 7px", fontSize: "0.64rem" }}
                    disabled={cartBusyId !== null}
                    onClick={startGroupOrder}
                    title="Create a shared link so friends can add dishes safely"
                  >
                    + group
                  </button>
                  <span key={cart.version} className="state-tag mono pop-badge">
                    v{cart.version}
                  </span>
                </>
              )}
            </div>
          </div>
          {cartError && <div className="alert-err" style={{ marginBottom: 8 }}>{cartError}</div>}
          {!cart || cart.items.length === 0 ? (
            <EmptyCartMascot />
          ) : (
            <>
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  fontSize: "0.84rem",
                  marginBottom: 8,
                }}
              >
                <strong>{cart.restaurant_name}</strong>
                <span className="mono" style={{ color: "var(--muted)" }}>
                  ~{cart.eta_minutes}m
                </span>
              </div>
              {cart.items.map((it) => (
                <div key={`${it.dish_id}_${it.quantity}`} className="r-line r-line-anim">
                  <DishThumb name={it.name} size={40} />
                  <div className="r-item-body">
                    <div className="r-item-top">
                      <span className="r-item-name">{it.name}</span>
                      <span className="mono">{formatINR(it.line_total_paise)}</span>
                    </div>
                    <div className="qty-bar">
                      <button
                        type="button"
                        className="qty-btn"
                        disabled={cartBusyId !== null}
                        onClick={() => updateCartQty(it.dish_id, it.quantity - 1)}
                        title="Decrease quantity"
                      >
                        −
                      </button>
                      <span className="mono qty-val">{it.quantity}</span>
                      <button
                        type="button"
                        className="qty-btn"
                        disabled={cartBusyId !== null || it.quantity >= 20}
                        onClick={() => updateCartQty(it.dish_id, it.quantity + 1)}
                        title="Increase quantity"
                      >
                        +
                      </button>
                      <button
                        type="button"
                        className="qty-btn del"
                        disabled={cartBusyId !== null}
                        onClick={() => updateCartQty(it.dish_id, 0)}
                        title="Remove dish"
                      >
                        ×
                      </button>
                    </div>
                  </div>
                </div>
              ))}
              <div style={{ marginTop: 8 }}>
                <div className="r-meta-row">
                  <span>Subtotal</span>
                  <span className="mono">{formatINR(cart.subtotal_paise)}</span>
                </div>
                <div className="r-meta-row">
                  <span>Delivery</span>
                  <span className="mono">{formatINR(cart.delivery_fee_paise)}</span>
                </div>
                <div className="r-meta-row">
                  <span>GST (5%)</span>
                  <span className="mono">{formatINR(cart.taxes_paise)}</span>
                </div>
              </div>
              <div className="r-total">
                <span>Total</span>
                <span key={cart.total_paise} className="mono pop-badge">
                  {formatINR(cart.total_paise)}
                </span>
              </div>
              {overBudget && (
                <div className="warn-callout">
                  Exceeds ₹{user.budget_rupees} soft budget. Explicit yes required to order.
                </div>
              )}
              <button
                type="button"
                className="btn btn-primary"
                style={{ width: "100%", marginTop: 10, padding: "8px 10px", fontSize: "0.8rem" }}
                disabled={cartBusyId !== null || streaming}
                onClick={quickPreviewFromPanel}
              >
                {cartBusyId === "__preview__" ? "Validating…" : "Preview & get confirmation"}
              </button>
            </>
          )}
        </section>

        <section className="receipt">
          <div className="receipt-head">
            <span className="receipt-title">Order Tracker</span>
            {activeOrder && (
              <span className={statusTagClass(activeOrder.status)}>
                {activeOrder.status}
              </span>
            )}
          </div>
          {!activeOrder ? (
            <p className="empty-note">
              Placed orders ride live over SSE here and in chat.
            </p>
          ) : (
            <>
              <DeliveryScooterTrack status={activeOrder.status} />
              <div className="sim-note">
                {activeOrder.status === "DELIVERED"
                  ? "🎉 Delivered! Happy New Year dining!"
                  : activeOrder.status === "OUT_FOR_DELIVERY"
                  ? "Arriving shortly (~48s in live demo simulation)"
                  : activeOrder.status === "CANCELLED"
                  ? "Cancelled — terminal state."
                  : "Live simulation (~2 min total PLACED → DELIVERED)"}
              </div>
              <div style={{ fontWeight: 700, fontSize: "0.88rem" }}>
                {activeOrder.restaurant_name}
              </div>
              <div
                className="mono"
                style={{ fontSize: "0.69rem", color: "var(--muted)", marginTop: 3 }}
              >
                {activeOrder.order_id} · {formatINR(activeOrder.total_paise)} · ~
                {activeOrder.eta_minutes}m
              </div>
              {activeOrder.status === "CANCELLED" ? (
                <div className="alert-err" style={{ marginTop: 10, marginBottom: 0 }}>
                  Cancelled — terminal state.
                </div>
              ) : (
                <div className="timeline">
                  {LIFECYCLE.map((st, idx) => {
                    const curIdx = LIFECYCLE.indexOf(activeOrder.status);
                    const cls =
                      idx < curIdx ? "done" : idx === curIdx ? "active" : "";
                    return (
                      <div key={st} className={`tl-row ${cls}`}>
                        <span className="tl-dot" />
                        <span>{st}</span>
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
                  Cancel order
                </button>
              )}
            </>
          )}
        </section>
      </aside>

      {groupOrder && (
        <div className="modal-backdrop" onClick={() => setGroupOrder(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="receipt-head" style={{ marginBottom: 10 }}>
              <span className="receipt-title">Group Order — {groupOrder.restaurant_name}</span>
              <span className="state-tag live">{groupOrder.status}</span>
            </div>
            <p className="empty-note" style={{ paddingTop: 0, marginBottom: 8 }}>
              Share this link with friends. Their picks are automatically checked against your{" "}
              <strong>{groupOrder.host_diet}</strong> diet
              {groupOrder.host_allergens.length ? ` & ${groupOrder.host_allergens.join(", ")} blocks` : ""}.
            </p>
            <div className="group-share-row">
              <input
                readOnly
                value={`${window.location.origin}/?group=${groupOrder.share_token}`}
                onClick={(e) => (e.target as HTMLInputElement).select()}
              />
              <button
                type="button"
                className="btn btn-line"
                style={{ padding: "6px 10px", fontSize: "0.75rem", whiteSpace: "nowrap" }}
                onClick={() => {
                  navigator.clipboard.writeText(
                    `${window.location.origin}/?group=${groupOrder.share_token}`
                  );
                  setCopiedGroup(true);
                  setTimeout(() => setCopiedGroup(false), 1800);
                }}
              >
                {copiedGroup ? "Copied!" : "Copy link"}
              </button>
            </div>
            <div className="group-modal-list">
              {groupOrder.items.map((it) => (
                <div key={it.item_id} className="r-line">
                  <DishThumb name={it.name} size={32} />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div className="r-item-top">
                      <span className="r-item-name">{it.quantity}× {it.name}</span>
                      <span className="mono">{formatINR(it.line_total_paise)}</span>
                    </div>
                    <div className="mono" style={{ fontSize: "0.64rem", color: "var(--accent)" }}>
                      {it.member_name}
                    </div>
                  </div>
                </div>
              ))}
            </div>
            <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
              <button
                type="button"
                className="btn btn-primary"
                style={{ flex: 1 }}
                disabled={cartBusyId !== null || groupOrder.items.length === 0}
                onClick={mergeGroupOrder}
              >
                Pull {groupOrder.items.length} item(s) into my cart ({formatINR(groupOrder.subtotal_paise)})
              </button>
              <button
                type="button"
                className="btn btn-line"
                onClick={() => setGroupOrder(null)}
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      {showProfileModal && (
        <div className="modal-backdrop" onClick={() => setShowProfileModal(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3 style={{ fontFamily: "var(--display)", fontSize: "1.15rem", marginBottom: 14 }}>
              Edit Profile
            </h3>
            <form onSubmit={handleSaveProfile}>
              <div className="row-2">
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
              <div className="row-2">
                <div className="field">
                  <label>Soft budget (₹)</label>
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
                <label>Allergens to hard-block</label>
                <div className="tag-row">
                  {ALLERGENS.map((a) => (
                    <button
                      type="button"
                      key={a}
                      className={`tag ${allergens.includes(a) ? "selected" : ""}`}
                      onClick={() => toggleAllergen(a)}
                    >
                      {a}
                    </button>
                  ))}
                </div>
              </div>
              <div style={{ display: "flex", gap: 8, marginTop: 14 }}>
                <button className="btn btn-primary" style={{ flex: 1 }}>
                  Save changes
                </button>
                <button
                  type="button"
                  className="btn btn-line"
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
