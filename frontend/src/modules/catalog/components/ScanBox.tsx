import React, { useEffect, useRef, useState } from 'react';
import { scanBox, type ScanResult } from '../lib/scanBox';

type Props = {
  lang: string;
  /** What the form already holds. A field with text in it is never overwritten by a scan (#1738). */
  current?: { name?: string; nameAr?: string; active?: string; strength?: string; qty?: string };
  onResult: (r: ScanResult) => void;
};

/**
 * "Scan the box" row for the Add Medicine form: camera or photo, then a review of what was read before anything is
 * written. The pharmacist accepts or discards, and accepted values only fill fields that are still empty (#1738).
 */
export const ScanBox: React.FC<Props> = ({ lang, current, onResult }) => {
  const ar = lang === 'ar';
  const [cam, setCam] = useState(false);
  const [busy, setBusy] = useState(false);
  const [count, setCount] = useState(0);
  const [msg, setMsg] = useState('');
  const [pending, setPending] = useState<ScanResult | null>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const stopCam = () => { streamRef.current?.getTracks().forEach((t) => t.stop()); streamRef.current = null; setCam(false); };
  useEffect(() => stopCam, []);

  const run = async (src: CanvasImageSource, w: number, h: number) => {
    setBusy(true);
    setMsg(ar ? 'بقرا النص... (أول مرة بياخد وقت أطول)' : 'Reading the text... (the first scan takes longer)');
    try {
      const r = await scanBox(src, w, h);
      const found = [r.name, r.nameAr, r.active, r.strength, r.qty].filter(Boolean).length;
      if (!found) {
        setPending(null);
        setMsg(ar ? 'مقدرتش أقرا حاجة. جرّب صورة أوضح.' : 'Could not read anything. Try a clearer photo.');
        return;
      }
      // Nothing is written until the pharmacist accepts: the scan is a suggestion, not an edit.
      setPending(r);
      setMsg(ar ? 'دي اللي قريته. راجعها ووافق قبل ما تتكتب.' : 'This is what I read. Review it and accept before it is written.');
    } catch (e: any) {
      setMsg((ar ? 'فشلت القراءة: ' : 'Scan failed: ') + (e?.message || ''));
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (cam && videoRef.current && streamRef.current) { videoRef.current.srcObject = streamRef.current; videoRef.current.play().catch(() => {}); }
  }, [cam]);

  const openCam = async () => {
    try {
      const s = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
      streamRef.current = s;
      setCam(true);
      setMsg(ar ? 'ثبّت العلبة والكتابة ناحية الكاميرا.' : 'Hold the box steady, text facing the camera.');
    } catch (e: any) {
      setMsg((ar ? 'الكاميرا مش متاحة. ارفع صورة بدلها. ' : 'Camera not available. Upload a photo instead. ') + (e?.message || ''));
    }
  };

  const capture = async () => {
    for (let i = 3; i > 0; i--) { setCount(i); await new Promise((r) => setTimeout(r, 1000)); }
    setCount(0);
    const v = videoRef.current;
    if (v && v.videoWidth) await run(v, v.videoWidth, v.videoHeight);
  };

  const onFile = async (f?: File) => {
    if (!f) return;
    const img = new Image();
    img.src = URL.createObjectURL(f);
    try {
      await img.decode();
      await run(img, img.naturalWidth, img.naturalHeight);
    } catch {
      // a file the browser cannot decode (HEIC, a broken image) rejects here: say so instead of staying silent
      setMsg(ar ? 'مقدرتش أفتح الصورة. جرّب صورة JPG أو PNG.' : 'Could not open that photo. Try a JPG or PNG.');
    } finally { URL.revokeObjectURL(img.src); }
  };

  return (
    <div className="sm:col-span-2 p-3 rounded-2xl bg-slate-50 border border-dashed border-slate-300 space-y-2" data-testid="scan-box">
      <div className="flex items-center gap-3">
        <div className="flex-1">
          <div className="text-xs font-semibold text-slate-700">{ar ? 'سكان للعلبة (اختياري)' : 'Scan the box (optional)'}</div>
          <div className="text-[11px] text-slate-400">{ar ? 'بيقرا الاسم والمادة الفعالة والتركيز والعدد. الخانات اللي فيها كتابة مش بتتغيّر.' : 'Reads name, active ingredient, strength and count. Fields you already filled are never changed.'}</div>
        </div>
        <input ref={fileRef} type="file" accept="image/*" className="hidden" onChange={(e) => { onFile(e.target.files?.[0]); e.target.value = ''; }} />
        <button type="button" disabled={busy || cam} onClick={openCam} className="px-3 py-2 rounded-xl bg-teal-700 disabled:opacity-50 text-white text-xs font-bold cursor-pointer">
          {ar ? 'سكان بالكاميرا' : 'Scan with camera'}
        </button>
        <button type="button" disabled={busy} onClick={() => fileRef.current?.click()} className="px-3 py-2 rounded-xl border border-slate-300 bg-white text-xs font-bold cursor-pointer disabled:opacity-50">
          {ar ? 'ارفع صورة' : 'Upload photo'}
        </button>
      </div>
      {cam && (
        <div className="flex items-center gap-3">
          <div className="relative">
            <video ref={videoRef} autoPlay playsInline muted className="w-56 rounded-xl bg-black" />
            {count > 0 && <div className="absolute inset-0 flex items-center justify-center text-5xl font-extrabold text-white drop-shadow">{count}</div>}
          </div>
          <div className="flex flex-col gap-2">
            <button type="button" disabled={busy || count > 0} onClick={capture} className="px-3 py-2 rounded-xl bg-teal-700 disabled:opacity-50 text-white text-xs font-bold cursor-pointer">
              {ar ? 'صوّر وقرا (بعد 3 ثواني)' : 'Capture and read (in 3 s)'}
            </button>
            <button type="button" onClick={stopCam} className="px-3 py-2 rounded-xl border border-slate-300 bg-white text-xs font-bold cursor-pointer">{ar ? 'اقفل الكاميرا' : 'Close camera'}</button>
          </div>
        </div>
      )}
      {msg && <div className="text-[11px] text-slate-600" role="status">{msg}</div>}
      {pending && (() => {
        type Row = { key: 'name' | 'nameAr' | 'active' | 'strength' | 'qty'; label: string; value: string; conf?: number };
        const rows = [
          { key: 'name', label: ar ? 'الاسم بالإنجليزي' : 'Name (English)', value: pending.name, conf: pending.conf.name },
          { key: 'nameAr', label: ar ? 'الاسم بالعربي' : 'Name (Arabic)', value: pending.nameAr },
          {
            key: 'active',
            // Say which line it came from: an explicit "contains" read is not the same claim as an inferred one.
            label: pending.activeSource
              ? (ar ? `المادة الفعالة · ${pending.activeSource === 'contains' ? 'من سطر contains' : 'من سطر المادة'}` : `Active ingredient · from ${pending.activeSource} line`)
              : (ar ? 'المادة الفعالة' : 'Active ingredient'),
            value: pending.active,
            conf: pending.conf.active,
          },
          { key: 'strength', label: ar ? 'التركيز' : 'Strength', value: pending.strength },
          { key: 'qty', label: ar ? 'العدد' : 'Count', value: pending.qty },
        ] as Row[];
        const shown = rows.filter((r) => r.value);
        const writes = shown.filter((r) => !(current?.[r.key] || '').trim()).length;
        return (
          <div className="rounded-xl border border-slate-200 bg-white p-3 space-y-2" data-testid="scan-preview">
            <div className="text-[11px] font-semibold text-slate-700">{ar ? 'اللي قريته من الصورة' : 'What I read from the photo'}</div>
            <table className="w-full text-[11px]">
              <tbody>
                {shown.map((r) => (
                  <tr key={String(r.key)} className="border-t border-slate-100">
                    <td className="py-1 pe-2 text-slate-500 whitespace-nowrap">{r.label}</td>
                    <td className="py-1 pe-2 font-semibold text-slate-800">{r.value}</td>
                    <td className="py-1 pe-2 text-slate-400 whitespace-nowrap">
                      {r.conf != null ? (ar ? `دقة ${Math.round(r.conf)}%` : `${Math.round(r.conf)}% sure`) : ''}
                    </td>
                    <td className="py-1 text-end whitespace-nowrap">
                      {(current?.[r.key] || '').trim()
                        ? <span className="text-amber-700">{ar ? 'سايبه — فيه كتابة' : 'Kept — already filled'}</span>
                        : <span className="text-teal-700">{ar ? 'هيتكتب' : 'Will fill'}</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="flex items-center gap-2">
              <button type="button" onClick={() => { onResult(pending); setPending(null); setMsg(ar ? 'اتكتبت الخانات الفاضية بس.' : 'Only the empty fields were filled.'); }}
                className="px-3 py-1.5 rounded-lg bg-teal-700 text-white text-[11px] font-bold cursor-pointer">
                {writes > 0 ? (ar ? `وافق واملأ ${writes}` : `Accept and fill ${writes}`) : (ar ? 'تمام، مفيش جديد' : 'OK, nothing new')}
              </button>
              <button type="button" onClick={() => { setPending(null); setMsg(ar ? 'اتلغى. النموذج زي ما هو.' : 'Discarded. The form is unchanged.'); }}
                className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white text-[11px] font-bold cursor-pointer">
                {ar ? 'اتجاهل' : 'Discard'}
              </button>
            </div>
          </div>
        );
      })()}
    </div>
  );
};
