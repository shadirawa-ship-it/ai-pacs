import { useEffect, useMemo, useRef, useState } from "react";
import { api, type Instance, type Series } from "../api";

interface Frame {
  instance: string;
  frame: number;
}

/** Lightweight stack viewer using server-rendered previews. Use OHIF for full diagnostic tools. */
export default function ImageViewer({ series, jumpTo }: { series: Series | null; jumpTo?: Frame | null }) {
  const [instances, setInstances] = useState<Instance[]>([]);
  const [idx, setIdx] = useState(0);
  const [invert, setInvert] = useState(false);
  const [zoom, setZoom] = useState(1);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!series) return;
    setInstances([]);
    setIdx(0);
    api<Instance[]>(`/api/series/${series.id}/instances`).then(setInstances).catch(() => setInstances([]));
  }, [series]);

  const frames: Frame[] = useMemo(() => {
    if (instances.length === 1 && instances[0].frames > 1) {
      return Array.from({ length: instances[0].frames }, (_, f) => ({ instance: instances[0].id, frame: f }));
    }
    return instances.map((i) => ({ instance: i.id, frame: 0 }));
  }, [instances]);

  useEffect(() => {
    if (!jumpTo || !frames.length) return;
    const i = frames.findIndex((f) => f.instance === jumpTo.instance && f.frame === jumpTo.frame);
    if (i >= 0) setIdx(i);
  }, [jumpTo, frames]);

  // preload neighbours for smooth scrolling
  useEffect(() => {
    for (const d of [1, 2, -1]) {
      const f = frames[idx + d];
      if (f) new Image().src = `/api/instances/${f.instance}/preview?frame=${f.frame}`;
    }
  }, [idx, frames]);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      if (e.ctrlKey) setZoom((z) => Math.min(6, Math.max(0.5, z - e.deltaY * 0.002)));
      else setIdx((i) => Math.min(frames.length - 1, Math.max(0, i + Math.sign(e.deltaY))));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [frames.length]);

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown" || e.key === "ArrowRight") setIdx((i) => Math.min(frames.length - 1, i + 1));
    if (e.key === "ArrowUp" || e.key === "ArrowLeft") setIdx((i) => Math.max(0, i - 1));
    if (e.key === "i") setInvert((v) => !v);
  };

  if (!series) return <div className="viewer empty-viewer muted">Select a series</div>;
  const cur = frames[idx];

  return (
    <div className="viewer" tabIndex={0} onKeyDown={onKey} ref={box}>
      <div className="viewer-toolbar">
        <span>
          {series.modality} · S{series.number} {series.description}
        </span>
        <span className="spacer" />
        <button className="ghost sm" onClick={() => setInvert((v) => !v)} title="Invert (i)">Invert</button>
        <button className="ghost sm" onClick={() => setZoom(1)} title="Reset zoom (Ctrl+wheel to zoom)">1:1</button>
      </div>
      <div className="viewport">
        {cur ? (
          <img
            src={`/api/instances/${cur.instance}/preview?frame=${cur.frame}`}
            alt={`image ${idx + 1}`}
            style={{ transform: `scale(${zoom})`, filter: invert ? "invert(1)" : undefined }}
            draggable={false}
          />
        ) : (
          <span className="muted">Loading…</span>
        )}
        <div className="overlay tl">{frames.length ? `${idx + 1} / ${frames.length}` : ""}</div>
        <div className="overlay br">Preview (8-bit). Use the full viewer for diagnosis.</div>
      </div>
      {frames.length > 1 && (
        <input
          className="slider"
          type="range"
          min={0}
          max={frames.length - 1}
          value={idx}
          onChange={(e) => setIdx(+e.target.value)}
        />
      )}
    </div>
  );
}
