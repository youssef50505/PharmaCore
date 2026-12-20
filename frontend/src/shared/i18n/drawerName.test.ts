import { describe, expect, it } from 'vitest';
import { drawerName } from './drawerName';

describe('drawer names', () => {
  it('reads the product default in the screen language', () => {
    expect(drawerName('Main', 'ar')).toBe('الدرج الرئيسي');
    expect(drawerName('Main', 'en')).toBe('Main');
  });

  it('never touches a name the pharmacy chose', () => {
    expect(drawerName('درج الكاشير', 'ar')).toBe('درج الكاشير');
    expect(drawerName('Counter 2', 'ar')).toBe('Counter 2');
    expect(drawerName('main', 'ar')).toBe('main'); // exact match only
    expect(drawerName('', 'ar')).toBe('');
  });
});
