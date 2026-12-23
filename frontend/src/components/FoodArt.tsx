"use client";
// What: Hand-crafted editorial cartoon SVG food thumbnails, empty-cart mascot, scooter tracker, and snowfall.
// Why: Adds joyful interactive visuals and seasonal winter charm with zero external image URLs or bloat.

import React from "react";
import { dishCategory } from "@/lib/dishes";

const DISH_CDN = "https://cdn.jsdelivr.net/gh/Kishan12111/TwiggyAccioJob@1c7bbdb/frontend/public/dishes";

export function DishThumb({ name, size = 44 }: { name: string; size?: number }) {
  const cat = dishCategory(name);
  return (
    <span className="dish-thumb" style={{ width: size, height: size }} title={name}>
      {/* Real cropped food photos committed in frontend/public/dishes/ & served from pinned jsDelivr CDN. */}
      <img
        src={`${DISH_CDN}/${cat}.jpg`}
        alt={name}
        width={size}
        height={size}
        className="dish-photo"
        loading="lazy"
      />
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
      {delivered && (
        <div className="confetti-burst">
          <span className="cf c1" />
          <span className="cf c2" />
          <span className="cf c3" />
          <span className="cf c4" />
          <span className="cf c5" />
          <span className="cf c6" />
        </div>
      )}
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

const LIGHTS = Array.from({ length: 18 }, (_, i) => i);

export function NewYearGarland() {
  return (
    <div className="garland" aria-hidden="true">
      {LIGHTS.map((i) => (
        <span
          key={i}
          className={`bulb b${i % 4}`}
          style={{ animationDelay: `${(i % 5) * 0.45}s` }}
        />
      ))}
    </div>
  );
}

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
