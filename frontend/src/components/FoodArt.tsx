"use client";
// What: Hand-crafted editorial cartoon SVG food thumbnails, empty-cart mascot, scooter tracker, and snowfall.
// Why: Adds joyful interactive visuals and seasonal winter charm with zero external image URLs or bloat.

import React from "react";
import { dishCategory } from "@/lib/dishes";

export function DishThumb({ name, size = 44 }: { name: string; size?: number }) {
  const cat = dishCategory(name);
  return (
    <span className="dish-thumb" style={{ width: size, height: size }} title={name} aria-hidden="true">
      <svg viewBox="0 0 64 64" width={size} height={size}>
        <rect width="64" height="64" rx="12" fill="#f5f0e6" />
        {cat === "south_indian" && (
          <g>
            {/* Golden folded dosa + idli + sambar bowl */}
            <ellipse cx="32" cy="48" rx="22" ry="6" fill="#dfd7c8" />
            <ellipse cx="32" cy="45" rx="22" ry="6" fill="#fffdf8" stroke="#cfc5b3" strokeWidth="1.5" />
            <path d="M12 43 L44 26 Q52 24 52 33 L20 46 Q12 47 12 43Z" fill="#d9822b" stroke="#9b4f10" strokeWidth="1.4" />
            <path d="M16 42 L44 29" stroke="#f6c478" strokeWidth="2" strokeLinecap="round" opacity="0.8" />
            <ellipse cx="22" cy="36" rx="7" ry="4.5" fill="#fffdf7" stroke="#c8bfb0" strokeWidth="1.2" />
            <circle cx="44" cy="41" r="6" fill="#a63c14" />
            <circle cx="44" cy="40" r="4.3" fill="#e86f2c" />
            <circle cx="42.5" cy="39" r="1" fill="#6b8f3c" />
            <path className="steam-wisp" d="M42 32 Q40 28 42 24" stroke="#b9ad99" strokeWidth="1.5" fill="none" strokeLinecap="round" />
            <path className="steam-wisp delay" d="M46 31 Q48 27 46 23" stroke="#b9ad99" strokeWidth="1.5" fill="none" strokeLinecap="round" />
          </g>
        )}
        {cat === "biryani" && (
          <g>
            {/* Clay handi with saffron rice & mint */}
            <ellipse cx="32" cy="52" rx="18" ry="4.5" fill="#dcd3c2" />
            <path d="M14 34 Q14 52 32 52 Q50 52 50 34 Z" fill="#c45a28" stroke="#853512" strokeWidth="1.4" />
            <ellipse cx="32" cy="34" rx="18" ry="7" fill="#fff8ea" stroke="#853512" strokeWidth="1.4" />
            <ellipse cx="32" cy="33" rx="14" ry="4.8" fill="#f7c862" />
            <ellipse cx="27" cy="33" rx="3" ry="1.4" fill="#fffaf0" />
            <ellipse cx="36" cy="34" rx="3.2" ry="1.4" fill="#fffaf0" />
            <ellipse cx="32" cy="31" rx="2.5" ry="1.2" fill="#e06b1f" />
            <path d="M31 30 Q26 24 23 27 Q27 32 31 30Z" fill="#2d7a46" />
            <path d="M33 30 Q39 24 41 28 Q37 32 33 30Z" fill="#3a9456" />
            <path className="steam-wisp" d="M26 24 Q24 19 26 14" stroke="#b9ad99" strokeWidth="1.6" fill="none" strokeLinecap="round" />
            <path className="steam-wisp delay" d="M38 23 Q40 18 38 13" stroke="#b9ad99" strokeWidth="1.6" fill="none" strokeLinecap="round" />
          </g>
        )}
        {cat === "curry" && (
          <g>
            {/* Rich curry bowl with cream swirl & naan */}
            <path d="M40 15 Q52 12 53 26 L44 33 L36 25 Z" fill="#f0d39d" stroke="#b58845" strokeWidth="1.3" />
            <circle cx="45" cy="21" r="1.2" fill="#a87433" />
            <circle cx="48" cy="24" r="1" fill="#a87433" />
            <ellipse cx="30" cy="50" rx="18" ry="4.5" fill="#dcd3c2" />
            <path d="M12 31 Q12 50 30 50 Q48 50 48 31 Z" fill="#2f2e2a" />
            <ellipse cx="30" cy="31" rx="18" ry="6.5" fill="#d9480f" stroke="#2f2e2a" strokeWidth="1.4" />
            <path d="M22 31 Q28 27 36 30 Q38 33 30 34 Q24 34 27 31" stroke="#fff7eb" strokeWidth="2" fill="none" strokeLinecap="round" />
            <circle cx="31" cy="29" r="2.2" fill="#2d7a46" />
            <path className="steam-wisp" d="M24 23 Q22 18 25 14" stroke="#b9ad99" strokeWidth="1.5" fill="none" strokeLinecap="round" />
          </g>
        )}
        {cat === "chaat" && (
          <g>
            {/* Trio of crisp stuffed puris with sev & pomegranate */}
            <ellipse cx="32" cy="49" rx="22" ry="6" fill="#dfd7c8" />
            <ellipse cx="32" cy="45" rx="22" ry="6.5" fill="#fffdf8" stroke="#c8beb0" strokeWidth="1.4" />
            <circle cx="22" cy="37" r="9" fill="#d99a4e" stroke="#966121" strokeWidth="1.3" />
            <circle cx="41" cy="37" r="9" fill="#d99a4e" stroke="#966121" strokeWidth="1.3" />
            <circle cx="31" cy="28" r="9.5" fill="#e6ab5e" stroke="#966121" strokeWidth="1.3" />
            <ellipse cx="22" cy="34" rx="5" ry="2.6" fill="#3e8e4f" />
            <ellipse cx="41" cy="34" rx="5" ry="2.6" fill="#a83226" />
            <ellipse cx="31" cy="25" rx="5.5" ry="3" fill="#fff7e2" />
            <circle cx="29" cy="24" r="1.4" fill="#c41e3a" />
            <circle cx="33" cy="25" r="1.4" fill="#c41e3a" />
            <circle cx="40" cy="33" r="1.3" fill="#f7c862" />
            <circle cx="21" cy="33" r="1.3" fill="#c41e3a" />
          </g>
        )}
        {cat === "chinese" && (
          <g>
            {/* Noodle bowl + chopsticks + manchurian */}
            <line x1="36" y1="14" x2="54" y2="28" stroke="#8a5a32" strokeWidth="2.4" strokeLinecap="round" />
            <line x1="40" y1="11" x2="56" y2="24" stroke="#a67244" strokeWidth="2.2" strokeLinecap="round" />
            <ellipse cx="30" cy="50" rx="18" ry="4.5" fill="#dcd3c2" />
            <path d="M12 31 Q12 50 30 50 Q48 50 48 31 Z" fill="#1e2426" />
            <ellipse cx="30" cy="31" rx="18" ry="6.5" fill="#f4cf7a" stroke="#1e2426" strokeWidth="1.4" />
            <path d="M17 30 Q24 25 32 30 Q39 34 44 29" stroke="#b37b1d" strokeWidth="1.8" fill="none" strokeLinecap="round" />
            <path d="M19 33 Q26 28 34 32 Q40 35 42 32" stroke="#b37b1d" strokeWidth="1.5" fill="none" strokeLinecap="round" />
            <circle cx="24" cy="28" r="4" fill="#9c3818" />
            <circle cx="34" cy="27" r="3.6" fill="#2d7a46" />
            <path className="steam-wisp" d="M26 22 Q24 17 27 13" stroke="#b9ad99" strokeWidth="1.5" fill="none" strokeLinecap="round" />
          </g>
        )}
        {cat === "salad_bowl" && (
          <g>
            {/* Fresh grain bowl with avocado, tomato & paneer */}
            <ellipse cx="32" cy="50" rx="18" ry="4.5" fill="#dcd3c2" />
            <path d="M12 32 Q12 50 32 50 Q52 50 52 32 Z" fill="#e8e2d6" stroke="#b8af9e" strokeWidth="1.4" />
            <ellipse cx="32" cy="32" rx="20" ry="7" fill="#5da65e" />
            <circle cx="23" cy="30" r="4.5" fill="#e04638" />
            <circle cx="24.3" cy="29" r="1.2" fill="#f9b3ab" />
            <path d="M35 28 Q45 26 44 34 Q36 36 35 28Z" fill="#a8d16f" stroke="#45782c" strokeWidth="1.2" />
            <rect x="27" y="30" width="7" height="6" rx="1.5" fill="#fffaf0" stroke="#c8bfa8" strokeWidth="1.2" />
            <circle cx="36" cy="36" r="1.6" fill="#f5c351" />
            <circle cx="20" cy="36" r="1.5" fill="#f5c351" />
          </g>
        )}
        {cat === "rolls_paratha" && (
          <g>
            {/* Flaky golden roll in paper wrap + mint dip */}
            <ellipse cx="32" cy="50" rx="20" ry="5" fill="#dcd3c2" />
            <g transform="rotate(-18 30 34)">
              <rect x="14" y="25" width="34" height="17" rx="8" fill="#e2a64b" stroke="#996218" strokeWidth="1.4" />
              <ellipse cx="16" cy="33.5" rx="4.5" ry="7.8" fill="#c94b1e" stroke="#996218" strokeWidth="1.2" />
              <circle cx="15" cy="31" r="1.5" fill="#5ca84f" />
              <circle cx="16.5" cy="35.5" r="1.4" fill="#fff6e0" />
              <rect x="28" y="24.5" width="21" height="18" rx="4" fill="#fffdf8" stroke="#c8beb0" strokeWidth="1.3" />
              <line x1="34" y1="25" x2="34" y2="42" stroke="#d9480f" strokeWidth="1.6" />
              <line x1="40" y1="25" x2="40" y2="42" stroke="#d9480f" strokeWidth="1.6" />
            </g>
            <circle cx="48" cy="45" r="6" fill="#fffdf8" stroke="#c8beb0" strokeWidth="1.2" />
            <circle cx="48" cy="45" r="4" fill="#3a9456" />
          </g>
        )}
        {cat === "dessert" && (
          <g>
            {/* Gulab jamun + saffron garnish */}
            <ellipse cx="32" cy="50" rx="18" ry="4.5" fill="#dcd3c2" />
            <path d="M13 33 Q13 50 32 50 Q51 50 51 33 Z" fill="#fffdf8" stroke="#bfb5a3" strokeWidth="1.4" />
            <ellipse cx="32" cy="33" rx="19" ry="6.2" fill="#f5deb3" stroke="#bfb5a3" strokeWidth="1.3" />
            <circle cx="26" cy="30" r="7.5" fill="#8b3e19" />
            <circle cx="24" cy="27.5" r="2" fill="#c97442" opacity="0.6" />
            <circle cx="38" cy="31" r="7" fill="#a04820" />
            <circle cx="36" cy="28.5" r="1.8" fill="#d98957" opacity="0.6" />
            <circle cx="32" cy="24" r="1.5" fill="#3a9456" />
            <circle cx="27" cy="23" r="1.1" fill="#f7c862" />
            <circle cx="37" cy="23" r="1.2" fill="#3a9456" />
          </g>
        )}
      </svg>
    </span>
  );
}

export function EmptyCartMascot() {
  return (
    <div className="empty-mascot-wrap">
      <svg className="mascot-bob" viewBox="0 0 110 76" width="96" height="66" aria-hidden="true">
        <ellipse cx="55" cy="68" rx="30" ry="5" fill="#ece6db" />
        {/* Tiny rolling wheels */}
        <circle cx="37" cy="60" r="6" fill="#2b2b28" />
        <circle cx="37" cy="60" r="2.2" fill="#f5f0e6" />
        <circle cx="71" cy="60" r="6" fill="#2b2b28" />
        <circle cx="71" cy="60" r="2.2" fill="#f5f0e6" />
        {/* Cart handle & body */}
        <path d="M18 20 L26 20 L31 48 L79 48 L86 24 L27 24" fill="#fffaf0" stroke="#161616" strokeWidth="2.4" strokeLinejoin="round" strokeLinecap="round" />
        <line x1="34" y1="32" x2="82" y2="32" stroke="#e4ddd0" strokeWidth="2" />
        <line x1="36" y1="40" x2="80" y2="40" stroke="#e4ddd0" strokeWidth="2" />
        {/* Cute terracotta smiling eyes */}
        <circle cx="48" cy="36" r="2.4" fill="#161616" />
        <circle cx="63" cy="36" r="2.4" fill="#161616" />
        <path d="M51 42 Q55.5 46 60 42" stroke="#d9480f" strokeWidth="2.1" fill="none" strokeLinecap="round" />
        {/* Little winter sparkle */}
        <path className="sparkle-twinkle" d="M90 12 L92 17 L97 19 L92 21 L90 26 L88 21 L83 19 L88 17 Z" fill="#d9480f" opacity="0.85" />
      </svg>
      <p className="empty-note" style={{ paddingTop: 2, textAlign: "center" }}>
        Your cart is waiting — ask Genie in English or Hinglish to fill it up.
      </p>
    </div>
  );
}

const STAGE_PROGRESS: Record<string, number> = {
  PLACED: 6,
  ACCEPTED: 26,
  PREPARING: 52,
  OUT_FOR_DELIVERY: 78,
  DELIVERED: 96,
  CANCELLED: 8,
};

export function DeliveryScooterTrack({ status }: { status: string }) {
  const pct = STAGE_PROGRESS[status] ?? 6;
  const moving = status === "PLACED" || status === "ACCEPTED" || status === "PREPARING" || status === "OUT_FOR_DELIVERY";
  const cancelled = status === "CANCELLED";
  const delivered = status === "DELIVERED";

  return (
    <div className="scooter-stage" aria-hidden="true">
      <div className="scooter-road">
        <div
          className={`scooter-fill ${cancelled ? "bad" : delivered ? "ok" : ""}`}
          style={{ width: `${pct}%` }}
        />
        <div
          className={`scooter-rider ${moving ? "riding" : ""} ${cancelled ? "stopped" : ""}`}
          style={{ left: `${pct}%` }}
        >
          {status === "PREPARING" ? (
            <svg viewBox="0 0 40 34" width="36" height="30">
              <path className="steam-wisp" d="M14 11 Q12 6 15 2" stroke="#d9480f" strokeWidth="1.8" fill="none" strokeLinecap="round" />
              <path className="steam-wisp delay" d="M22 10 Q24 5 21 2" stroke="#d9480f" strokeWidth="1.8" fill="none" strokeLinecap="round" />
              <rect x="8" y="14" width="22" height="14" rx="4" fill="#d9480f" stroke="#161616" strokeWidth="1.6" />
              <rect x="6" y="12" width="26" height="4" rx="2" fill="#161616" />
              <line x1="4" y1="18" x2="8" y2="18" stroke="#161616" strokeWidth="2" strokeLinecap="round" />
              <line x1="30" y1="18" x2="34" y2="18" stroke="#161616" strokeWidth="2" strokeLinecap="round" />
            </svg>
          ) : (
            <svg viewBox="0 0 46 34" width="40" height="30">
              {/* Puff trail while moving */}
              {moving && (
                <>
                  <circle className="puff" cx="4" cy="24" r="2.2" fill="#d9480f" opacity="0.35" />
                  <circle className="puff delay" cx="1" cy="21" r="1.5" fill="#d9480f" opacity="0.25" />
                </>
              )}
              {/* Delivery box */}
              <rect x="7" y="10" width="12" height="11" rx="2" fill={cancelled ? "#a61e22" : delivered ? "#1b6b3a" : "#d9480f"} stroke="#161616" strokeWidth="1.4" />
              {/* Rider helmet + winter scarf */}
              <circle cx="24" cy="9" r="4.8" fill="#161616" />
              <path d="M23 13 L18 15" stroke="#d9480f" strokeWidth="2.4" strokeLinecap="round" />
              <path d="M20 14 L26 20 L31 19" stroke="#161616" strokeWidth="2.2" fill="none" strokeLinecap="round" strokeLinejoin="round" />
              {/* Scooter body */}
              <path d="M12 22 L30 22 L35 16 L31 14" stroke="#161616" strokeWidth="2" fill="none" strokeLinecap="round" strokeLinejoin="round" />
              <path d="M11 22 L28 22 L28 25 L11 25 Z" fill="#fffaf0" stroke="#161616" strokeWidth="1.3" />
              {/* Wheels */}
              <circle className={moving ? "wheel-spin" : ""} cx="14" cy="27" r="4.2" fill="#161616" />
              <circle cx="14" cy="27" r="1.5" fill="#faf9f6" />
              <circle className={moving ? "wheel-spin" : ""} cx="33" cy="27" r="4.2" fill="#161616" />
              <circle cx="33" cy="27" r="1.5" fill="#faf9f6" />
            </svg>
          )}
        </div>
        <span className="home-flag" title="Delivery destination">
          {delivered ? "✓" : "⌂"}
        </span>
      </div>
    </div>
  );
}

const FLAKES = Array.from({ length: 22 }, (_, i) => ({
  id: i,
  left: `${(i * 4.7 + (i % 3) * 2.1) % 100}%`,
  delay: `${-(i * 0.9)}s`,
  dur: `${9 + (i % 5) * 2.4}s`,
  size: `${3 + (i % 3) * 1.6}px`,
  op: 0.35 + (i % 4) * 0.14,
}));

export function SnowOverlay({ enabled }: { enabled: boolean }) {
  if (!enabled) return null;
  return (
    <div className="snow-layer" aria-hidden="true">
      {FLAKES.map((f) => (
        <span
          key={f.id}
          className="snowflake"
          style={{
            left: f.left,
            width: f.size,
            height: f.size,
            opacity: f.op,
            animationDuration: f.dur,
            animationDelay: f.delay,
          }}
        />
      ))}
    </div>
  );
}
