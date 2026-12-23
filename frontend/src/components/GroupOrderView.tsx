"use client";
// What: Public shared-link view for friends adding dishes to a host's group order.
// Why: Zero login needed for friends while enforcing the host's diet & allergen guardrails in code.

import React, { useEffect, useState } from "react";
import { apiFetch, formatINR, GroupOrder } from "@/lib/api";
import { DishThumb } from "@/components/FoodArt";

export function GroupOrderView({ shareToken }: { shareToken: string }) {
  const [group, setGroup] = useState<GroupOrder | null>(null);
  const [memberName, setMemberName] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const saved = window.localStorage.getItem("twiggy_friend_name");
    if (saved) setMemberName(saved);
  }, []);

  async function load() {
    try {
      const res = await apiFetch<GroupOrder>(`/api/group/${shareToken}`, null);
      setGroup(res);
      setErr("");
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not load group order.");
    }
  }

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 4000);
    return () => window.clearInterval(timer);
  }, [shareToken]);

  async function addDish(dishId: string) {
    const clean = memberName.trim();
    if (!clean) {
      setErr("Enter your name first so the host knows what you picked.");
      return;
    }
    window.localStorage.setItem("twiggy_friend_name", clean);
    setBusy(true);
    setErr("");
    try {
      const res = await apiFetch<GroupOrder>(`/api/group/${shareToken}/items`, null, {
        method: "POST",
        body: JSON.stringify({ member_name: clean, dish_id: dishId, quantity: 1 }),
      });
      setGroup(res);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not add dish.");
    } finally {
      setBusy(false);
    }
  }

  async function removeItem(itemId: string) {
    setBusy(true);
    setErr("");
    try {
      const res = await apiFetch<GroupOrder>(
        `/api/group/${shareToken}/items/${itemId}`,
        null,
        { method: "DELETE" }
      );
      setGroup(res);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not remove item.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="group-page">
      <header className="group-top">
        <div>
          <span className="wordmark" style={{ fontSize: "1.45rem" }}>
            twiggy<span className="wordmark-dot">.</span>
          </span>
          <span className="wordmark-sub">group order</span>
        </div>
        <a href="/" className="btn btn-line" style={{ padding: "6px 12px", fontSize: "0.78rem", textDecoration: "none" }}>
          Open Genie
        </a>
      </header>

      {err && <div className="alert-err">{err}</div>}
      {!group ? (
        <p className="empty-note">Loading shared group order…</p>
      ) : (
        <div className="group-grid">
          <section className="group-menu-col">
            <div className="receipt" style={{ marginBottom: 14 }}>
              <div className="receipt-head">
                <span className="receipt-title">{group.restaurant_name}</span>
                <span className={`state-tag ${group.status === "OPEN" ? "live" : "ok"}`}>
                  {group.status}
                </span>
              </div>
              <div className="context-meta" style={{ fontSize: "0.78rem" }}>
                <span>~{group.restaurant.eta_minutes}m · {group.restaurant.city}</span>
                <span className="mono">host: {group.host_diet}</span>
                {group.host_allergens.map((a) => (
                  <span key={a} className="allergen-chip">no {a}</span>
                ))}
              </div>
              {group.hidden_unsafe_count > 0 && (
                <p className="empty-note" style={{ paddingTop: 6 }}>
                  {group.hidden_unsafe_count} unsafe dish(es) hidden automatically for the host&apos;s safety profile.
                </p>
              )}
              {group.status === "OPEN" && (
                <div className="field" style={{ marginTop: 10, marginBottom: 0 }}>
                  <label>Your name</label>
                  <input
                    value={memberName}
                    onChange={(e) => setMemberName(e.target.value)}
                    placeholder="e.g., Aarav"
                  />
                </div>
              )}
            </div>

            <div className="group-dish-list">
              {group.dishes.map((d) => (
                <div key={d.dish_id} className="group-dish-card">
                  <DishThumb name={d.name} size={46} />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontWeight: 600, fontSize: "0.86rem" }}>{d.name}</div>
                    <div className="mono" style={{ fontSize: "0.7rem", color: "var(--muted)" }}>
                      {d.veg_type}{d.jain_friendly ? " · jain" : ""} · spice {d.spice_level}/5 · {formatINR(d.price_paise)}
                    </div>
                  </div>
                  <button
                    className="btn btn-ink"
                    style={{ padding: "6px 12px", fontSize: "0.76rem" }}
                    disabled={busy || group.status !== "OPEN"}
                    onClick={() => addDish(d.dish_id)}
                  >
                    + Add
                  </button>
                </div>
              ))}
            </div>
          </section>

          <aside>
            <div className="receipt">
              <div className="receipt-head">
                <span className="receipt-title">Shared Bag</span>
                <span className="mono" style={{ fontSize: "0.72rem", color: "var(--muted)" }}>
                  {group.items.length} item{group.items.length === 1 ? "" : "s"}
                </span>
              </div>
              {group.items.length === 0 ? (
                <p className="empty-note">No dishes added yet — pick something on the left!</p>
              ) : (
                <>
                  {group.items.map((it) => (
                    <div key={it.item_id} className="r-line">
                      <DishThumb name={it.name} size={34} />
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div className="r-item-top">
                          <span className="r-item-name">{it.quantity}× {it.name}</span>
                          <span className="mono">{formatINR(it.line_total_paise)}</span>
                        </div>
                        <div className="mono" style={{ fontSize: "0.66rem", color: "var(--accent)" }}>
                          added by {it.member_name}
                        </div>
                      </div>
                      {group.status === "OPEN" && (
                        <button
                          type="button"
                          className="qty-btn del"
                          disabled={busy}
                          onClick={() => removeItem(it.item_id)}
                          title="Remove"
                        >
                          ×
                        </button>
                      )}
                    </div>
                  ))}
                  <div className="r-total">
                    <span>Subtotal</span>
                    <span className="mono">{formatINR(group.subtotal_paise)}</span>
                  </div>
                </>
              )}
              <p className="empty-note" style={{ paddingTop: 8 }}>
                {group.status === "MERGED"
                  ? "Host merged this bag into their cart for final confirmation."
                  : "Updates live every 4s. Only the host can place the final order."}
              </p>
            </div>
          </aside>
        </div>
      )}
    </main>
  );
}
