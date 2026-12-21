"use client";

import { useEffect, useRef, useState } from "react";

type DriverRow = {
  driver_number: string;
  tla: string | null;
  position: string | null;
  gap: string | null;
  interval: string | null;
  last_lap: string | null;
  sector1: string | null;
  sector2: string | null;
  sector3: string | null;
  status: string | null;
};

type LivePayload = {
  available: boolean;
  error?: string;
  updated_at?: string;
  session?: {
    name?: string | null;
    type?: string | null;
    meeting?: string | null;
    status?: string | null;
  };
  clock?: { Remaining?: string };
  track_status?: { Status?: string; Message?: string } | null;
  lap_count?: { CurrentLap?: number; TotalLaps?: number } | null;
  drivers?: DriverRow[];
};

function text(value: unknown): string {
  if (typeof value === "string" && value.trim()) return value.trim();
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return "";
}

function positionNumber(value: string | null): number {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? n : 999;
}

function shortMeeting(meeting: string | undefined): string {
  if (!meeting) return "Live timing";
  if (/qatar/i.test(meeting)) return "Qatar GP";
  if (/abu dhabi/i.test(meeting)) return "Abu Dhabi GP";
  return meeting
    .replace(/^FORMULA 1\s+/i, "")
    .replace(/\s+GRAND PRIX.*$/i, " GP");
}

function trackLabel(message: string | undefined): { label: string; tone: string } {
  const name = (message || "").toLowerCase();
  if (name.includes("red")) return { label: "Red", tone: "bg-red-600 text-white" };
  if (name.includes("vsc") || name.includes("virtual")) return { label: "VSC", tone: "bg-amber-400 text-black" };
  if (name.includes("sc") || name.includes("safety")) return { label: "SC", tone: "bg-amber-400 text-black" };
  if (name.includes("yellow")) return { label: "Yellow", tone: "bg-yellow-300 text-black" };
  if (name.includes("clear") || name.includes("green") || name === "1") {
    return { label: "Clear", tone: "bg-emerald-500 text-black" };
  }
  return { label: text(message) || "Track", tone: "bg-white/15 text-white" };
}

function statusLabel(status: string | null): string | null {
  if (!status || status === "on_track") return null;
  if (status === "pit" || status === "pit_in") return "PIT";
  if (status === "pit_out") return "OUT";
  if (status === "retired" || status === "out" || status === "stopped") return "OUT";
  return status.replaceAll("_", " ").toUpperCase();
}

export function FollowTiming() {
  const [data, setData] = useState<LivePayload | null>(null);
  const [ageMs, setAgeMs] = useState<number | null>(null);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [flashed, setFlashed] = useState<Record<string, number>>({});
  const previous = useRef<Map<string, { last: string; pos: number }>>(new Map());

  useEffect(() => {
    let cancelled = false;

    async function load() {
      try {
        const response = await fetch("/api/live-timing", { cache: "no-store" });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const body = (await response.json()) as LivePayload;
        if (cancelled) return;
        const now = Date.now();
        const nextFlash: Record<string, number> = {};
        for (const driver of body.drivers ?? []) {
          const last = text(driver.last_lap);
          const before = previous.current.get(driver.driver_number);
          if (last && before && before.last !== last) nextFlash[driver.driver_number] = now;
          previous.current.set(driver.driver_number, {
            last,
            pos: positionNumber(driver.position),
          });
        }
        if (Object.keys(nextFlash).length) {
          setFlashed((current) => ({ ...current, ...nextFlash }));
        }
        setData(body);
        setFetchError(null);
      } catch (error) {
        if (!cancelled) setFetchError(error instanceof Error ? error.message : "Request failed");
      }
    }

    load();
    const poll = window.setInterval(load, 1000);
    return () => {
      cancelled = true;
      window.clearInterval(poll);
    };
  }, []);

  useEffect(() => {
    if (!data?.updated_at) {
      setAgeMs(null);
      return;
    }
    const stamp = data.updated_at;
    const compute = () => setAgeMs(Date.now() - Date.parse(stamp));
    compute();
    const tick = window.setInterval(compute, 250);
    return () => window.clearInterval(tick);
  }, [data?.updated_at]);

  const live = ageMs !== null && ageMs < 5000;
  const session = data?.session;
  const drivers = [...(data?.drivers ?? [])].sort(
    (a, b) => positionNumber(a.position) - positionNumber(b.position),
  );
  const lap = data?.lap_count?.CurrentLap;
  const total = data?.lap_count?.TotalLaps;
  const track = trackLabel(data?.track_status?.Message || data?.track_status?.Status);
  const remaining = text(data?.clock?.Remaining);

  return (
    <div className="min-h-dvh bg-black text-white">
      <header className="sticky top-0 z-10 border-b border-white/10 bg-black/95 px-3 pt-[max(0.75rem,env(safe-area-inset-top))] pb-3 backdrop-blur">
        <div className="flex items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span
                className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wider ${
                  live ? "bg-red-600 text-white" : "bg-white/10 text-white/60"
                }`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${live ? "bg-white" : "bg-white/40"}`} />
                {live ? "Live" : "Idle"}
              </span>
              <span className="truncate font-mono text-[10px] uppercase tracking-widest text-white/50">
                {text(session?.status) || "Waiting"}
              </span>
            </div>
            <h1 className="truncate text-2xl font-black uppercase tracking-tight">
              {shortMeeting(session?.meeting || undefined)}
            </h1>
            <p className="font-mono text-[11px] uppercase tracking-widest text-white/45">
              {text(session?.name) || "No session"}
            </p>
          </div>
          <div className={`shrink-0 rounded-md px-3 py-2 text-center font-mono ${track.tone}`}>
            <div className="text-[10px] uppercase tracking-widest opacity-80">Track</div>
            <div className="text-sm font-bold">{track.label}</div>
          </div>
        </div>
        <div className="mt-3 grid grid-cols-2 gap-2">
          <div className="rounded-md bg-white/[0.06] px-3 py-2">
            <div className="font-mono text-[10px] uppercase tracking-widest text-white/40">Lap</div>
            <div className="font-mono text-xl font-semibold tabular-nums">
              {lap != null ? lap : "–"}
              {total != null ? <span className="text-sm text-white/40">/{total}</span> : null}
            </div>
          </div>
          <div className="rounded-md bg-white/[0.06] px-3 py-2">
            <div className="font-mono text-[10px] uppercase tracking-widest text-white/40">Remaining</div>
            <div className="truncate font-mono text-xl font-semibold tabular-nums">{remaining || "–"}</div>
          </div>
        </div>
      </header>

      {fetchError ? (
        <p className="px-3 py-2 font-mono text-sm text-red-300">Feed request failed: {fetchError}</p>
      ) : null}

      {!data?.available ? (
        <p className="px-4 py-10 text-center text-sm text-white/60">
          {data?.error || "Waiting for the live timing feed."}
        </p>
      ) : (
        <ol className="pb-[max(1rem,env(safe-area-inset-bottom))]">
          {drivers.map((driver) => {
            const pos = positionNumber(driver.position);
            const badge = statusLabel(driver.status);
            const retired = badge === "OUT";
            const expanded = open === driver.driver_number;
            const fresh = Date.now() - (flashed[driver.driver_number] || 0) < 1600;
            return (
              <li key={driver.driver_number} className="border-b border-white/10">
                <button
                  type="button"
                  className={`flex w-full items-center gap-3 px-3 py-2.5 text-left ${
                    retired ? "opacity-40" : ""
                  } ${badge === "PIT" ? "bg-yellow-400/[0.08]" : ""}`}
                  onClick={() =>
                    setOpen((current) => (current === driver.driver_number ? null : driver.driver_number))
                  }
                  aria-expanded={expanded}
                >
                  <span className="w-8 shrink-0 text-center font-mono text-lg font-bold tabular-nums">
                    {pos < 999 ? pos : "–"}
                  </span>
                  <span className="w-12 shrink-0 text-lg font-black tracking-wide">
                    {text(driver.tla) || driver.driver_number}
                  </span>
                  <span className="min-w-0 flex-1 truncate font-mono text-sm tabular-nums text-white/80">
                    {text(driver.gap) || text(driver.interval) || ""}
                  </span>
                  {badge ? (
                    <span className="shrink-0 rounded bg-white/10 px-1.5 py-0.5 font-mono text-[10px] font-semibold tracking-wider">
                      {badge}
                    </span>
                  ) : null}
                  <span
                    className={`w-[4.8rem] shrink-0 text-right font-mono text-sm font-semibold tabular-nums ${
                      fresh ? "text-emerald-300" : "text-white"
                    }`}
                  >
                    {text(driver.last_lap) || "–"}
                  </span>
                </button>
                {expanded ? (
                  <div className="grid grid-cols-4 gap-2 px-3 pb-3 font-mono text-xs">
                    <Sector label="Int" value={text(driver.interval)} />
                    <Sector label="S1" value={text(driver.sector1)} />
                    <Sector label="S2" value={text(driver.sector2)} />
                    <Sector label="S3" value={text(driver.sector3)} />
                  </div>
                ) : null}
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}

function Sector({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded bg-white/[0.05] px-2 py-1.5">
      <div className="text-[10px] uppercase tracking-widest text-white/40">{label}</div>
      <div className="tabular-nums text-white">{value || "–"}</div>
    </div>
  );
}
