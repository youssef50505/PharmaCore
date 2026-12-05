/**
 * The SVG chart set that replaced recharts: it must keep what the pages relied on - grid lines, both axes
 * with the pages' own formatters, grouped bars, lines and filled areas, and a hover tooltip. jsdom has no
 * layout, so the component falls back to 600x240 and the geometry is still asserted.
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { BarChart, Bar, LineChart, Line, AreaChart, Area, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from '@/shared/ui/charts';

const DATA = [
  { label: 'Nov 1', sales: 100, profit: 20 },
  { label: 'Nov 2', sales: 300, profit: 60 },
  { label: 'Nov 3', sales: 200, profit: 40 },
];

const wrap = (node: React.ReactNode) => render(<div style={{ width: 600, height: 240 }}><ResponsiveContainer>{node}</ResponsiveContainer></div>);

describe('charts', () => {
  it('draws a grid line per y tick and a label per tick, with the page formatter', () => {
    const { container } = wrap(
      <LineChart data={DATA}>
        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
        <XAxis dataKey="label" tickFormatter={(v: string) => `d:${v}`} />
        <YAxis tickFormatter={(v: number) => `${v} EGP`} />
        <Line dataKey="sales" name="Sales" stroke="#0d9488" />
      </LineChart>,
    );
    const gridLines = container.querySelectorAll('.chart-grid line');
    expect(gridLines.length).toBeGreaterThan(1);
    expect(gridLines[0].getAttribute('stroke')).toBe('#e2e8f0');
    const texts = [...container.querySelectorAll('text')].map((t) => t.textContent);
    expect(texts).toContain('0 EGP');
    expect(texts).toContain('d:Nov 2');
    expect(container.querySelectorAll('.chart-series path').length).toBe(1);
  });

  it('draws one bar per category per series, rounded at the top when the page asks for it', () => {
    const { container } = wrap(
      <BarChart data={DATA}>
        <XAxis dataKey="label" />
        <YAxis />
        <Bar dataKey="sales" name="Revenue" fill="#0d9488" radius={[8, 8, 0, 0]} />
        <Bar dataKey="profit" name="Profit" fill="#4f46e5" radius={[8, 8, 0, 0]} />
      </BarChart>,
    );
    const bars = container.querySelectorAll('.chart-series path');
    expect(bars.length).toBe(6); // 3 categories x 2 series
    expect(bars[0].getAttribute('d')).toContain('a8 8 0 0 1'); // rounded top corner
    expect(bars[0].getAttribute('fill')).toBe('#0d9488');
  });

  it('fills an area series under its line', () => {
    const { container } = wrap(
      <AreaChart data={DATA}>
        <XAxis dataKey="label" />
        <YAxis />
        <Area dataKey="sales" name="Sales" stroke="#0d9488" fill="#0d9488" fillOpacity={0.12} type="monotone" />
      </AreaChart>,
    );
    const paths = [...container.querySelectorAll('.chart-series path')];
    expect(paths.length).toBe(2); // the filled area and the line on top of it
    expect(paths[0].getAttribute('fill-opacity')).toBe('0.12');
    expect(paths[1].getAttribute('stroke')).toBe('#0d9488');
  });

  it('shows a tooltip with the label and every series value on hover', () => {
    const { container } = wrap(
      <LineChart data={DATA}>
        <XAxis dataKey="label" tickFormatter={(v: string) => `day ${v}`} />
        <YAxis />
        <Tooltip formatter={(v: any) => `${Number(v).toFixed(2)}`} labelFormatter={(l: any) => `on ${l}`} />
        <Line dataKey="sales" name="Sales" stroke="#0d9488" />
      </LineChart>,
    );
    expect(screen.queryByText('on Nov 2')).toBeNull();
    const svg = container.querySelector('svg.chart-svg') as SVGSVGElement;
    fireEvent.mouseMove(svg, { clientX: 320, clientY: 100 });
    expect(screen.getByText('on Nov 2')).toBeInTheDocument();
    expect(screen.getByText('300.00')).toBeInTheDocument();
    expect(screen.getByText('Sales')).toBeInTheDocument();
  });

  it('drops the last x label at a 420px Arabic card instead of printing two on top of each other', () => {
    const ar = Array.from({ length: 14 }, (_, i) => ({ label: `${String(i + 22).padStart(2, '0')} نوفمبر`, v: i }));
    ar[13].label = '٠٥ ديسمبر';
    const box = { width: 420, height: 240, top: 0, left: 0, right: 420, bottom: 240, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
    const spy = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(box);
    try {
      const { container } = render(
        <div style={{ width: 420, height: 240 }}>
          <ResponsiveContainer>
            <LineChart data={ar}>
              <XAxis dataKey="label" />
              <YAxis />
              <Line dataKey="v" />
            </LineChart>
          </ResponsiveContainer>
        </div>,
      );
      const xs = Array.from(container.querySelectorAll('.chart-x-text')).map((n) => n.textContent);
      expect(xs.length).toBeGreaterThan(1);
      // two labels printed on top of each other is worse than a missing last tick
      expect(xs).not.toContain(ar[13].label);
      expect(xs).toContain(ar[0].label);
    } finally {
      spy.mockRestore();
    }
  });

  it('renders an empty range as bare axes instead of crashing', () => {
    const { container } = wrap(
      <BarChart data={[]}>
        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
        <XAxis dataKey="label" />
        <YAxis />
        <Bar dataKey="sales" name="Revenue" fill="#0d9488" />
      </BarChart>,
    );
    expect(container.querySelectorAll('.chart-series path').length).toBe(0);
    expect(container.querySelectorAll('.chart-grid line').length).toBeGreaterThan(0);
  });
});
