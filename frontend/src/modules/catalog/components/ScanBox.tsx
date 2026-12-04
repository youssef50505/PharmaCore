import React, { useEffect, useRef, useState } from 'react';
import { scanBox, type ScanResult } from '../lib/scanBox';

type Props = { lang: string; onResult: (r: ScanResult) => void };

/** "Scan the box" row for the Add Medicine form: camera or photo, then fills name, active ingredient, strength and count. */
export const ScanBox: React.FC<Props> = ({ lang, onResult }) => {
  const ar = lang === 'ar';
  const [cam, setCam] = useState(false);
  const [busy, setBusy] = useState(false);
  const [count, setCount] = useState(0);
  const [msg, setMsg] = useState('');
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
      onResult(r);
      const found = [r.name, r.nameAr, r.active, r.strength, r.qty].filter(Boolean).length;
      setMsg(found ? (ar ? 'اتملّت الخانات. راجعها وصحّح لو فيه غلط.' : 'Fields filled. Check them and fix anything wrong.') : (ar ? 'مقدرتش أقرا حاجة. جرّب صورة أوضح.' : 'Could not read anything. Try a clearer photo.'));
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
          <div className="text-[11px] text-slate-400">{ar ? 'بيملّا الاسم والمادة الفعالة والتركيز والعدد. الباقي بإيدك.' : 'Fills name, active ingredient, strength and count. You fill the rest.'}</div>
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
    </div>
  );
};
