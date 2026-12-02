import { describe, expect, it } from 'vitest';
import { isJsonFeed } from '../src/updater/autoUpdater';
import { releaseNotesToText } from '../src/updater/installer';

describe('isJsonFeed', () => {
  it('treats the real GitHub API host as a JSON feed', () => {
    expect(isJsonFeed('https://api.github.com/repos/youssef50505/PharmaCore/releases/latest')).toBe(true);
  });

  it('rejects look-alike hosts that merely contain api.github.com', () => {
    expect(isJsonFeed('https://api.github.com.evil.example/feed')).toBe(false);
    expect(isJsonFeed('https://evil.example/api.github.com/feed')).toBe(false);
    expect(isJsonFeed('https://evil.example/?u=api.github.com')).toBe(false);
  });

  it('treats .json documents as JSON and plain folders as latest.yml', () => {
    expect(isJsonFeed('https://updates.example/feed.json')).toBe(true);
    expect(isJsonFeed('https://updates.example/feed')).toBe(false);
    expect(isJsonFeed('not a url')).toBe(false);
  });
});

describe('releaseNotesToText', () => {
  it('decodes entities once: &amp;lt; stays literal text', () => {
    expect(releaseNotesToText('a &amp;lt; b')).toBe('a &lt; b');
  });

  it('strips encoded tags after decoding instead of reviving them', () => {
    const out = releaseNotesToText('&lt;script&gt;alert(1)&lt;/script&gt;hi');
    expect(out).toBe('alert(1)hi');
    expect(out).not.toContain('<');
  });

  it('strips nested tag fragments until stable', () => {
    const out = releaseNotesToText('<<script>script>alert(1)</</script>script>ok');
    expect(out ?? '').not.toMatch(/<script/i);
  });

  it('keeps line breaks from block markup and decodes &amp; normally', () => {
    expect(releaseNotesToText('<p>one</p><p>two</p>')).toBe('one\ntwo');
    expect(releaseNotesToText('fish &amp; chips')).toBe('fish & chips');
  });
});
