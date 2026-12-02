import React, { useState } from 'react';
import { Pill } from 'lucide-react';

interface Props {
  src?: string | null;
  name: string;
  size?: number;
  className?: string;
}

// Only sources we expect ever reach the <img>: data URLs from shrinkImage, same-origin
// paths, or plain http(s) URLs. Anything else (a javascript: or data:text/html URL typed
// into a medicine's picture field, say) falls back to the placeholder.
export function safeImageSrc(src: string | null | undefined): string | undefined {
  if (!src) return undefined;
  // A URL never needs a raw HTML meta-character; removing them up front keeps an
  // injected string from ever becoming markup.
  const value = src.trim().replace(/[<>"']/g, '');
  if (!value) return undefined;
  if (value.startsWith('data:image/') || value.startsWith('/')) return value;
  try {
    const url = new URL(value);
    if (url.protocol === 'https:' || url.protocol === 'http:') return value;
  } catch {
    /* not a URL: rejected below */
  }
  return undefined;
}

// Box picture of a medicine. Shows a clean placeholder when there is no picture or it fails to load.
export const MedImage: React.FC<Props> = ({ src, name, size = 40, className = '' }) => {
  const [failed, setFailed] = useState(false);
  const initials = (name || '?').trim().slice(0, 2).toUpperCase();
  const safeSrc = safeImageSrc(src);
  if (safeSrc && !failed) {
    return (
      <img
        src={safeSrc}
        alt={name}
        loading="lazy"
        onError={() => setFailed(true)}
        style={{ width: size, height: size }}
        className={`rounded-lg object-contain bg-white border border-slate-200 ${className}`}
      />
    );
  }
  return (
    <div
      style={{ width: size, height: size }}
      className={`rounded-lg bg-gradient-to-br from-teal-50 to-slate-100 border border-slate-200 flex flex-col items-center justify-center text-teal-700 shrink-0 ${className}`}
      title={name}
    >
      <Pill style={{ width: size * 0.4, height: size * 0.4 }} />
      {size >= 56 && <span className="text-[10px] font-bold text-slate-400 leading-none mt-0.5">{initials}</span>}
    </div>
  );
};

// Shrinks a photo in the browser to max 320px and returns a small JPEG data URL (under ~100 KB).
export async function shrinkImage(file: File, maxSide = 320): Promise<string> {
  const bitmapUrl = URL.createObjectURL(file);
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const i = new Image();
      i.onload = () => resolve(i);
      i.onerror = () => reject(new Error('Cannot read image'));
      i.src = bitmapUrl;
    });
    const scale = Math.min(1, maxSide / Math.max(img.width, img.height));
    const w = Math.round(img.width * scale);
    const h = Math.round(img.height * scale);
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d')!;
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, w, h);
    ctx.drawImage(img, 0, 0, w, h);
    let q = 0.85;
    let out = canvas.toDataURL('image/jpeg', q);
    while (out.length > 130000 && q > 0.4) {
      q -= 0.1;
      out = canvas.toDataURL('image/jpeg', q);
    }
    return out;
  } finally {
    URL.revokeObjectURL(bitmapUrl);
  }
}
