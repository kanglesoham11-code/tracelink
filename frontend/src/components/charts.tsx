import { useEffect, useMemo, useState } from "react";
import { SEVERITY_COLOR } from "../lib/format";

function buildPath(values: number[], width: number, height: number, padding = 2) {
  if (values.length === 0) return { line: "", area: "" };
  const max = Math.max(...values, 1);
  const min = 0;
  const stepX = values.length > 1 ? (width - padding * 2) / (values.length - 1) : 0;
  const points = values.map((value, index) => {
    const x = padding + index * stepX;
    const y = height - padding - ((value - min) / (max - min || 1)) * (height - padding * 2);
    return [x, y] as const;
  });
  let line = `M ${points[0][0]} ${points[0][1]}`;
  for (let index = 1; index < points.length; index += 1) {
    const [px, py] = points[index - 1];
    const [cx, cy] = points[index];
    const midX = (px + cx) / 2;
    line += ` C ${midX} ${py}, ${midX} ${cy}, ${cx} ${cy}`;
  }
  const area = `${line} L ${points[points.length - 1][0]} ${height} L ${points[0][0]} ${height} Z`;
  return { line, area };
}

export function Sparkline({
  values,
  color = "#d7f26a",
  height = 34,
  className = "",
}: {
  values: number[];
  color?: string;
  height?: number;
  className?: string;
}) {
  const width = 120;
  const path = useMemo(() => buildPath(values, width, height, 2), [values, height]);
  const id = useMemo(() => `spark-${Math.random().toString(36).slice(2, 8)}`, []);
  return (
    <svg viewBox={`0 0 ${width} ${height}`} className={className} preserveAspectRatio="none" style={{ width: "100%", height }}>
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.22" />
          <stop offset="100%" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={path.area} fill={`url(#${id})`} />
      <path d={path.line} fill="none" stroke={color} strokeWidth="1.4" strokeLinecap="round" />
    </svg>
  );
}

export function AreaChart({
  data,
  color = "#d7f26a",
  height = 148,
}: {
  data: { label: string; value: number }[];
  color?: string;
  height?: number;
}) {
  const width = 640;
  const [hover, setHover] = useState<number | null>(null);
  const values = data.map((point) => point.value);
  const max = Math.max(...values, 1);
  const id = useMemo(() => `area-${Math.random().toString(36).slice(2, 8)}`, []);
  const stepX = data.length > 1 ? (width - 24) / (data.length - 1) : 0;
  const points = data.map((point, index) => {
    const x = 12 + index * stepX;
    const y = height - 18 - (point.value / max) * (height - 40);
    return { x, y, ...point };
  });
  let line = "";
  if (points.length) {
    line = `M ${points[0].x} ${points[0].y}`;
    for (let index = 1; index < points.length; index += 1) {
      const previous = points[index - 1];
      const current = points[index];
      const midX = (previous.x + current.x) / 2;
      line += ` C ${midX} ${previous.y}, ${midX} ${current.y}, ${current.x} ${current.y}`;
    }
  }
  const area = points.length ? `${line} L ${points[points.length - 1].x} ${height - 18} L ${points[0].x} ${height - 18} Z` : "";
  const active = hover !== null ? points[hover] : null;

  return (
    <div className="relative">
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="w-full"
        style={{ height }}
        preserveAspectRatio="none"
        onMouseLeave={() => setHover(null)}
        onMouseMove={(event) => {
          const rect = event.currentTarget.getBoundingClientRect();
          const ratio = (event.clientX - rect.left) / rect.width;
          const index = Math.round(ratio * (points.length - 1));
          setHover(Math.max(0, Math.min(points.length - 1, index)));
        }}
      >
        <defs>
          <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={color} stopOpacity="0.2" />
            <stop offset="100%" stopColor={color} stopOpacity="0" />
          </linearGradient>
        </defs>
        {[0.25, 0.5, 0.75].map((fraction) => (
          <line
            key={fraction}
            x1="0"
            x2={width}
            y1={(height - 18) * fraction + 10}
            y2={(height - 18) * fraction + 10}
            stroke="rgba(255,255,255,0.045)"
            strokeDasharray="2 5"
          />
        ))}
        <path d={area} fill={`url(#${id})`} />
        <path d={line} fill="none" stroke={color} strokeWidth="1.6" strokeLinecap="round" />
        {active && (
          <>
            <line x1={active.x} x2={active.x} y1={8} y2={height - 18} stroke="rgba(255,255,255,0.14)" />
            <circle cx={active.x} cy={active.y} r="3" fill={color} stroke="#0b0f11" strokeWidth="1.5" />
          </>
        )}
      </svg>
      {active && (
        <div
          className="pointer-events-none absolute top-0 rounded-md border border-white/10 bg-[#0a0e10]/95 px-2 py-1 text-[10.5px] text-mist-200 shadow-xl"
          style={{ left: `${(active.x / width) * 100}%`, transform: "translateX(-50%)" }}
        >
          <span className="mono text-mist-400">{active.label}</span>{" "}
          <span className="tnum font-medium text-mist-50">{active.value.toLocaleString()}</span>
        </div>
      )}
    </div>
  );
}

export function BarsChart({
  data,
  color = "#7fb6d9",
  height = 148,
}: {
  data: { label: string; value: number }[];
  color?: string;
  height?: number;
}) {
  const max = Math.max(...data.map((point) => point.value), 1);
  return (
    <div className="flex items-end gap-[5px]" style={{ height }}>
      {data.map((point) => (
        <div key={point.label} className="group relative flex h-full flex-1 items-end" title={`${point.label}: ${point.value}`}>
          <div
            className="w-full rounded-t-[2px] transition-all duration-200 group-hover:brightness-125"
            style={{
              height: `${Math.max(3, (point.value / max) * 100)}%`,
              background: `linear-gradient(180deg, ${color}bb 0%, ${color}33 100%)`,
              borderTop: `1.5px solid ${color}`,
            }}
          />
        </div>
      ))}
    </div>
  );
}

export function MixBars({
  items,
  max,
}: {
  items: { type: string; label: string; count: number; severity: string }[];
  max?: number;
}) {
  const ceiling = max ?? Math.max(...items.map((item) => item.count), 1);
  return (
    <div className="flex flex-col gap-[7px]">
      {items.map((item) => (
        <div key={item.type} className="group flex items-center gap-3">
          <span className="mono w-8 shrink-0 text-[10.5px] text-mist-500">{item.type}</span>
          <span className="w-[152px] shrink-0 truncate text-[11.5px] text-mist-300" title={item.label}>
            {item.label}
          </span>
          <div className="relative h-[6px] flex-1 overflow-hidden rounded-full bg-white/[0.045]">
            <div
              className="absolute inset-y-0 left-0 rounded-full transition-all duration-500"
              style={{
                width: `${Math.max(1.5, (item.count / ceiling) * 100)}%`,
                background: SEVERITY_COLOR[item.severity] ?? "#7fb6d9",
                opacity: 0.85,
              }}
            />
          </div>
          <span className="tnum w-6 shrink-0 text-right text-[11px] text-mist-300">{item.count}</span>
        </div>
      ))}
    </div>
  );
}

export function Donut({
  segments,
  total,
  size = 132,
}: {
  segments: { label: string; value: number; color: string }[];
  total: number;
  size?: number;
}) {
  const radius = 46;
  const circumference = 2 * Math.PI * radius;
  let offset = 0;
  return (
    <div className="relative shrink-0" style={{ width: size, height: size }}>
      <svg viewBox="0 0 120 120" className="h-full w-full -rotate-90">
        <circle cx="60" cy="60" r={radius} fill="none" stroke="rgba(255,255,255,0.055)" strokeWidth="9" />
        {segments.map((segment) => {
          const fraction = total > 0 ? segment.value / total : 0;
          const dash = fraction * circumference;
          const element = (
            <circle
              key={segment.label}
              cx="60"
              cy="60"
              r={radius}
              fill="none"
              stroke={segment.color}
              strokeWidth="9"
              strokeDasharray={`${Math.max(0, dash - 2)} ${circumference}`}
              strokeDashoffset={-offset}
              strokeLinecap="butt"
              opacity="0.9"
            />
          );
          offset += dash;
          return element;
        })}
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="tnum text-[22px] font-semibold tracking-[-0.03em] text-mist-50">{total}</span>
        <span className="eyebrow mt-0.5">cases</span>
      </div>
    </div>
  );
}

export function Countdown({ deadline, compact = false }: { deadline: string | null; compact?: boolean }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const interval = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(interval);
  }, []);
  if (!deadline) return <span className="text-mist-500">—</span>;
  const target = new Date(deadline).getTime();
  const delta = target - now;
  const overdue = delta < 0;
  const abs = Math.abs(delta);
  const hours = Math.floor(abs / 3_600_000);
  const minutes = Math.floor((abs % 3_600_000) / 60_000);
  const seconds = Math.floor((abs % 60_000) / 1000);
  const urgent = !overdue && abs < 6 * 3_600_000;
  return (
    <span
      className={`mono tnum ${compact ? "text-[11px]" : "text-[13px]"} font-medium ${overdue ? "text-crimson" : urgent ? "text-amber" : "text-mist-100"}`}
    >
      {overdue ? "−" : ""}
      {hours.toString().padStart(2, "0")}:{minutes.toString().padStart(2, "0")}:{seconds.toString().padStart(2, "0")}
    </span>
  );
}

export function ConfidenceRing({ value, size = 44 }: { value: number; size?: number }) {
  const radius = 16;
  const circumference = 2 * Math.PI * radius;
  const dash = Math.max(0, Math.min(1, value)) * circumference;
  const color = value >= 0.85 ? "#6fe3b4" : value >= 0.7 ? "#d7f26a" : "#f0b354";
  return (
    <div className="relative shrink-0" style={{ width: size, height: size }} title={`${Math.round(value * 100)}% confidence`}>
      <svg viewBox="0 0 40 40" className="h-full w-full -rotate-90">
        <circle cx="20" cy="20" r={radius} fill="none" stroke="rgba(255,255,255,0.07)" strokeWidth="3" />
        <circle
          cx="20"
          cy="20"
          r={radius}
          fill="none"
          stroke={color}
          strokeWidth="3"
          strokeDasharray={`${dash} ${circumference}`}
          strokeLinecap="round"
        />
      </svg>
      <span className="tnum absolute inset-0 flex items-center justify-center text-[10px] font-semibold text-mist-200">
        {Math.round(value * 100)}
      </span>
    </div>
  );
}
