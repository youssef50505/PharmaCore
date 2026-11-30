import { describe, expect, it } from 'vitest';
import { StartupTiming } from '../src/logging/startupTiming';

describe('StartupTiming', () => {
  it('reports each step in milliseconds from the process origin', () => {
    let t = 1000;
    const timing = new StartupTiming(() => t, 1000);
    t = 1910;
    expect(timing.mark('splash')).toBe(910);
    t = 5200;
    expect(timing.mark('engine')).toBe(4200);
    expect(timing.summary()).toBe('splash 910ms, engine 4200ms');
  });

  it('is empty before any step is marked and never negative', () => {
    const timing = new StartupTiming(() => 990, 1000);
    expect(timing.summary()).toBe('');
    expect(timing.mark('early')).toBe(0);
  });

  it('reports the elapsed time since the origin', () => {
    const timing = new StartupTiming(() => 1750, 1000);
    expect(timing.elapsed()).toBe(750);
  });
});
