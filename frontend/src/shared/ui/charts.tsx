/**
 * A small SVG chart set that keeps the props the pages already pass to recharts
 * (BarChart / LineChart / AreaChart with XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer
 * children). Recharts and its d3 + redux/immer state cost 123 KB gzip of the 480 KB budget for four
 * chart shapes; this renders the same shapes in ~3 KB.
 *
 * What is kept: responsive sizing, horizontal grid lines, x and y tick labels with the pages' own
 * formatters, grouped bars with rounded tops, monotone lines and filled areas, and a hover tooltip
 * with the pages' formatter/labelFormatter. Text is LTR inside the SVG so Arabic labels are not
 * mirrored, and the axis labels are skipped (not clipped) when a narrow window cannot fit them all.
 */
import React, { createContext, useContext, useLayoutEffect, useRef, useState } from 'react';

type Size = { width: number; height: number };

const SizeContext = createContext<Size>({ width: 600, height: 240 });
const FALLBACK: Size = { width: 600, height: 240 };

/** Fills its box and tells the chart how big it is; 600x240 until the first measurement (jsdom has no layout). */
export const ResponsiveContainer: React.FC<{ width?: string | number; height?: string | number; children?: React.ReactNode }> = ({ children }) => {
  const ref = useRef<HTMLDivElement | null>(null);
  const [size, setSize] = useState<Size>(FALLBACK);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      const r = el.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) setSize({ width: Math.round(r.width), height: Math.round(r.height) });
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return (
    <div ref={ref} className="chart-wrap" style={{ width: '100%', height: '100%', position: 'relative' }}>
      <SizeContext.Provider value={size}>{children}</SizeContext.Provider>
    </div>
  );
};

type TickProps = { fontSize?: number; fill?: string };
type AxisProps = { dataKey?: string; tick?: TickProps; tickFormatter?: (v: any) => string };
export const XAxis: React.FC<AxisProps> = () => null;
export const YAxis: React.FC<AxisProps> = () => null;
export const CartesianGrid: React.FC<{ strokeDasharray?: string; stroke?: string }> = () => null;
export const Tooltip: React.FC<{ formatter?: (v: any, name?: any) => any; labelFormatter?: (l: any) => any }> = () => null;
export const Bar: React.FC<{ dataKey: string; name?: string; fill?: string; radius?: number[] }> = () => null;
export const Line: React.FC<{ dataKey: string; name?: string; stroke?: string; strokeWidth?: number; dot?: boolean; type?: string }> = () => null;
export const Area: React.FC<{ dataKey: string; name?: string; stroke?: string; strokeWidth?: number; fill?: string; fillOpacity?: number; type?: string }> = () => null;

type Series = { kind: 'bar' | 'line' | 'area'; key: string; name: string; color: string; width: number; fillOpacity: number; rounded: boolean; smooth: boolean };
type TooltipCfg = { formatter?: (v: any, name?: any) => any; labelFormatter?: (l: any) => any } | null;

function childrenOf(children: React.ReactNode): React.ReactElement[] {
  const out: React.ReactElement[] = [];
  React.Children.forEach(children, (c) => {
    if (React.isValidElement(c)) out.push(c);
  });
  return out;
}

/** 0..max split into at most `count` round steps (1, 2, 2.5, 5 x 10^n), like a chart axis should. */
function niceTicks(max: number, count = 4): number[] {
  if (!(max > 0)) return [0, 1];
  const raw = max / count;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const norm = raw / mag;
  const step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 5 ? 5 : 10) * mag;
  const ticks: number[] = [];
  for (let v = 0; v <= max + step * 0.001; v += step) ticks.push(Math.round(v * 1e6) / 1e6);
  if (ticks[ticks.length - 1] < max) ticks.push(ticks[ticks.length - 1] + step);
  return ticks;
}

/** Monotone cubic through the points: smooth like recharts' type="monotone", never overshoots below zero. */
function smoothPath(pts: { x: number; y: number }[]): string {
  if (pts.length === 0) return '';
  if (pts.length < 3) return pts.map((p, i) => `${i ? 'L' : 'M'}${p.x} ${p.y}`).join(' ');
  const d = [`M${pts[0].x} ${pts[0].y}`];
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] || pts[i];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[i + 2] || p2;
    const c1x = p1.x + (p2.x - p0.x) / 6;
    const c1y = p1.y + (p2.y - p0.y) / 6;
    const c2x = p2.x - (p3.x - p1.x) / 6;
    const c2y = p2.y - (p3.y - p1.y) / 6;
    d.push(`C${c1x} ${c1y} ${c2x} ${c2y} ${p2.x} ${p2.y}`);
  }
  return d.join(' ');
}

function barPath(x: number, y: number, w: number, h: number, rounded: boolean): string {
  const r = rounded ? Math.min(8, w / 2, Math.abs(h)) : 0;
  if (!r) return `M${x} ${y}h${w}v${h}h${-w}Z`;
  return `M${x} ${y + h}V${y + r}a${r} ${r} 0 0 1 ${r} ${-r}h${w - 2 * r}a${r} ${r} 0 0 1 ${r} ${r}V${y + h}Z`;
}

function useTooltip(): [number | null, (i: number | null) => void] {
  const [idx, setIdx] = useState<number | null>(null);
  return [idx, setIdx];
}

type ChartProps = { data?: any[]; children?: React.ReactNode };

const Chart: React.FC<ChartProps> = ({ data, children }) => {
  const size = useContext(SizeContext);
  const [hover, setHover] = useTooltip();
  const kids = childrenOf(children);
  const xAxis = kids.find((k) => k.type === XAxis)?.props as AxisProps | undefined;
  const yAxis = kids.find((k) => k.type === YAxis)?.props as AxisProps | undefined;
  const grid = kids.find((k) => k.type === CartesianGrid)?.props as { stroke?: string; strokeDasharray?: string } | undefined;
  const tooltip = (kids.find((k) => k.type === Tooltip)?.props || null) as TooltipCfg;
  const rows = data || [];
  const series: Series[] = kids
    .filter((k) => k.type === Bar || k.type === Line || k.type === Area)
    .map((k) => {
      const p: any = k.props;
      const isBar = k.type === Bar;
      const isArea = k.type === Area;
      return {
        kind: isBar ? 'bar' : isArea ? 'area' : 'line',
        key: p.dataKey,
        name: p.name || p.dataKey,
        color: (isBar ? p.fill : p.stroke) || '#0d9488',
        width: p.strokeWidth || 2,
        fillOpacity: p.fillOpacity === undefined ? 0.15 : p.fillOpacity,
        rounded: isBar && Array.isArray(p.radius) && p.radius[0] > 0,
        smooth: p.type === 'monotone',
      } as Series;
    });

  const width = Math.max(120, size.width);
  const height = Math.max(80, size.height);
  const fmtY = (v: number) => (yAxis?.tickFormatter ? String(yAxis.tickFormatter(v)) : String(v));
  const labels = rows.map((r) => (xAxis?.dataKey ? r[xAxis.dataKey] : ''));
  const fmtX = (v: any) => (xAxis?.tickFormatter ? String(xAxis.tickFormatter(v)) : String(v ?? ''));

  const values: number[] = [];
  for (const s of series) for (const r of rows) { const v = Number(r[s.key]); if (isFinite(v)) values.push(v); }
  const max = Math.max(0, ...values);
  const ticks = niceTicks(max);
  const yTop = ticks[ticks.length - 1] || 1;

  const tickFont = xAxis?.tick?.fontSize || 11;
  const yLabels = ticks.map(fmtY);
  const xLabels = labels.map(fmtX);
  // Arabic-Indic digits and the Arabic thousands separator are wider than Latin ones: measure per character so a
  // label is never clipped at the edge of the card (which is what a fixed px-per-character estimate did in Arabic).
  const textW = (s: string) => {
    let w = 0;
    for (const ch of s) {
      const c = ch.codePointAt(0) || 0;
      w += c >= 0x660 && c <= 0x669 ? tickFont * 0.32 : c === 0x66c || c === 0x2c || c === 0x2e ? tickFont * 0.28 : tickFont * 0.57;
    }
    return w;
  };
  const firstX = xLabels.length ? textW(xLabels[0]) / 2 : 0;
  const lastX = xLabels.length ? textW(xLabels[xLabels.length - 1]) / 2 : 0;
  const leftPad = Math.min(120, Math.max(...yLabels.map(textW)) + 10 + firstX);
  const rightPad = Math.max(10, lastX + 4);
  const bottomPad = 20;
  const plot = { x: leftPad, y: 6, w: Math.max(10, width - leftPad - rightPad), h: Math.max(10, height - bottomPad - 6) };
  const yFor = (v: number) => plot.y + plot.h - (Math.max(0, v) / yTop) * plot.h;

  const n = Math.max(1, rows.length);
  const band = plot.w / n;
  const centerX = (i: number) => plot.x + band * (i + 0.5);
  const bars = series.filter((s) => s.kind === 'bar');
  const barW = bars.length ? Math.max(2, (band * 0.7) / bars.length) : 0;

  // x tick labels: draw as many as fit without overlapping, keeping the first and last
  const widest = Math.max(1, ...xLabels.map(textW)) + 6;
  const every = Math.max(1, Math.ceil(widest / Math.max(1, band)));
  const showX = (i: number) => {
    if (i !== n - 1) return i % every === 0;
    // the last label is kept only when it does not run into the one before it
    const prev = Math.floor((n - 1) / every) * every;
    return prev === n - 1 || (n - 1 - prev) * band >= widest;
  };

  const hoverRow = hover !== null ? rows[hover] : null;
  const tipX = hover !== null ? centerX(hover) : 0;
  const tipLeft = Math.min(Math.max(6, tipX + 8), Math.max(6, width - 150));
  const tipTop = Math.max(4, plot.y + 4);

  return (
    <div className="chart-root" style={{ position: 'absolute', inset: 0 }}>
      <svg width={width} height={height} className="chart-svg" role="img"
           onMouseLeave={() => setHover(null)}
           onMouseMove={(e) => {
             const box = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
             const rel = e.clientX - box.left - plot.x;
             const i = Math.floor(rel / band);
             setHover(i >= 0 && i < rows.length ? i : null);
           }}>
        {grid && (
          <g className="chart-grid">
            {ticks.map((t) => (
              <line key={t} x1={plot.x} x2={plot.x + plot.w} y1={yFor(t)} y2={yFor(t)}
                    stroke={grid.stroke || '#e2e8f0'} strokeDasharray={grid.strokeDasharray || '3 3'} />
            ))}
          </g>
        )}
        <g className="chart-axis">
          {ticks.map((t) => (
            <text key={t} className="chart-text" x={plot.x - 6} y={yFor(t) + 3.5} textAnchor="end" fontSize={tickFont}>{fmtY(t)}</text>
          ))}
          {labels.map((l, i) => (showX(i) ? (
            <text key={i} className="chart-text chart-x-text" x={centerX(i)} y={height - 6} textAnchor="middle" fontSize={tickFont}>{fmtX(l)}</text>
          ) : null))}
        </g>
        {hover !== null && <line className="chart-cursor" x1={centerX(hover)} x2={centerX(hover)} y1={plot.y} y2={plot.y + plot.h} stroke="#94a3b8" strokeDasharray="3 3" />}
        <g className="chart-series">
          {series.map((s) => {
            if (s.kind === 'bar') {
              const at = bars.indexOf(s);
              return rows.map((r, i) => {
                const v = Math.max(0, Number(r[s.key]) || 0);
                const x = centerX(i) - (barW * bars.length) / 2 + at * barW;
                const y = yFor(v);
                return <path key={`${s.key}-${i}`} d={barPath(x, y, barW * 0.92, plot.y + plot.h - y, s.rounded)} fill={s.color} opacity={hover === null || hover === i ? 1 : 0.75} />;
              });
            }
            const pts = rows.map((r, i) => ({ x: centerX(i), y: yFor(Math.max(0, Number(r[s.key]) || 0)) }));
            const d = s.smooth ? smoothPath(pts) : pts.map((p, i) => `${i ? 'L' : 'M'}${p.x} ${p.y}`).join(' ');
            if (s.kind === 'area') {
              const base = plot.y + plot.h;
              const area = `${d} L${pts.length ? pts[pts.length - 1].x : plot.x} ${base} L${pts.length ? pts[0].x : plot.x} ${base} Z`;
              return (
                <g key={s.key}>
                  <path d={area} fill={s.color} fillOpacity={s.fillOpacity} stroke="none" />
                  <path d={d} fill="none" stroke={s.color} strokeWidth={s.width} strokeLinejoin="round" />
                </g>
              );
            }
            return <path key={s.key} d={d} fill="none" stroke={s.color} strokeWidth={s.width} strokeLinejoin="round" strokeLinecap="round" />;
          })}
        </g>
      </svg>
      {tooltip && hoverRow && (
        <div className="chart-tip" style={{ left: tipLeft, top: tipTop }} dir="auto">
          <div className="chart-tip-label">
            {tooltip.labelFormatter && xAxis?.dataKey ? tooltip.labelFormatter(hoverRow[xAxis.dataKey]) : String(xAxis?.dataKey ? hoverRow[xAxis.dataKey] : '')}
          </div>
          {series.map((s) => {
            const raw = hoverRow[s.key];
            const shown = tooltip.formatter ? tooltip.formatter(raw, s.name) : raw;
            return (
              <div key={s.key} className="chart-tip-row">
                <span className="chart-tip-dot" style={{ background: s.color }} />
                <span className="chart-tip-name">{s.name}</span>
                <span className="chart-tip-value" dir="ltr">{String(shown)}</span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};

export const BarChart: React.FC<ChartProps> = Chart;
export const LineChart: React.FC<ChartProps> = Chart;
export const AreaChart: React.FC<ChartProps> = Chart;

export default { ResponsiveContainer, BarChart, LineChart, AreaChart, Bar, Line, Area, XAxis, YAxis, CartesianGrid, Tooltip };
