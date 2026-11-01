// Chart components built on TradingView Lightweight Charts (Apache-2.0; attribution shown by the library logo).
import { useEffect, useRef } from "react";
import {
  AreaSeries,
  CandlestickSeries,
  createChart,
  createSeriesMarkers,
  LineSeries,
  type IChartApi,
  type SeriesMarkerBar,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";

const PALETTE = ["#2563eb", "#f59e0b", "#10b981", "#ec4899", "#8b5cf6", "#06b6d4", "#ef4444", "#84cc16"];

export interface Bars {
  time: number[];
  open: number[];
  high: number[];
  low: number[];
  close: number[];
}

export interface Overlay {
  name: string;
  values: (number | null)[];
  pane: 0 | 1;
}

export interface Marker {
  time: number;
  kind: "long_entry" | "long_exit" | "short_entry" | "short_exit";
  text?: string;
}

/** Create a chart in a div and dispose it on unmount or when deps change. */
function useChart(build: (chart: IChartApi) => void, deps: unknown[], height: number) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current) return;
    const chart = createChart(ref.current, {
      height,
      autoSize: true,
      layout: { background: { color: "#ffffff" }, textColor: "#334155", fontSize: 12 },
      grid: { vertLines: { color: "#f1f5f9" }, horzLines: { color: "#f1f5f9" } },
      rightPriceScale: { borderColor: "#e2e8f0" },
      timeScale: { borderColor: "#e2e8f0" },
    });
    build(chart);
    chart.timeScale().fitContent();
    return () => chart.remove();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return ref;
}

/** Pair times with values, skipping nulls (warm-up). */
function line(time: number[], values: (number | null)[]) {
  const out: { time: UTCTimestamp; value: number }[] = [];
  values.forEach((v, i) => {
    if (v !== null && Number.isFinite(v)) out.push({ time: time[i] as UTCTimestamp, value: v });
  });
  return out;
}

const MARKER_STYLE: Record<Marker["kind"], Pick<SeriesMarkerBar<Time>, "position" | "shape" | "color">> = {
  long_entry: { position: "belowBar", shape: "arrowUp", color: "#16a34a" },
  long_exit: { position: "aboveBar", shape: "arrowDown", color: "#dc2626" },
  short_entry: { position: "aboveBar", shape: "arrowDown", color: "#9333ea" },
  short_exit: { position: "belowBar", shape: "arrowUp", color: "#9333ea" },
};

/** Candlesticks with indicator overlays (pane 0), oscillators (pane 1) and signal/trade markers. */
export function PriceChart({ bars, overlays = [], markers = [], height = 420 }: {
  bars: Bars;
  overlays?: Overlay[];
  markers?: Marker[];
  height?: number;
}) {
  const ref = useChart(
    (chart) => {
      const candles = chart.addSeries(CandlestickSeries, {
        upColor: "#16a34a",
        downColor: "#dc2626",
        borderVisible: false,
        wickUpColor: "#16a34a",
        wickDownColor: "#dc2626",
      });
      candles.setData(
        bars.time.map((t, i) => ({
          time: t as UTCTimestamp,
          open: bars.open[i],
          high: bars.high[i],
          low: bars.low[i],
          close: bars.close[i],
        })),
      );
      overlays.forEach((o, i) => {
        const s = chart.addSeries(
          LineSeries,
          { color: PALETTE[i % PALETTE.length], lineWidth: 2, title: o.name, priceLineVisible: false, lastValueVisible: false },
          o.pane,
        );
        s.setData(line(bars.time, o.values));
      });
      if (overlays.some((o) => o.pane === 1)) chart.panes()[1]?.setHeight(Math.round(height * 0.28));
      const sorted = [...markers].sort((a, b) => a.time - b.time);
      createSeriesMarkers(
        candles,
        sorted.map((m) => ({ time: m.time as UTCTimestamp, ...MARKER_STYLE[m.kind], text: m.text })),
      );
    },
    [bars, overlays, markers, height],
    height,
  );
  return <div ref={ref} className="chart" style={{ height }} />;
}

/** Strategy vs benchmark equity lines. */
export function EquityChart({ time, equity, benchmark, height = 300 }: {
  time: number[];
  equity: number[];
  benchmark: number[];
  height?: number;
}) {
  const ref = useChart(
    (chart) => {
      chart.addSeries(LineSeries, { color: "#2563eb", lineWidth: 2, title: "Strategy" }).setData(line(time, equity));
      chart
        .addSeries(LineSeries, { color: "#94a3b8", lineWidth: 2, title: "Buy & hold", lineStyle: 2 })
        .setData(line(time, benchmark));
    },
    [time, equity, benchmark],
    height,
  );
  return <div ref={ref} className="chart" style={{ height }} />;
}

/** Underwater (drawdown) chart in percent. */
export function DrawdownChart({ time, drawdown, height = 180 }: { time: number[]; drawdown: number[]; height?: number }) {
  const ref = useChart(
    (chart) => {
      chart
        .addSeries(AreaSeries, {
          lineColor: "#dc2626",
          topColor: "rgba(220,38,38,0.05)",
          bottomColor: "rgba(220,38,38,0.35)",
          lineWidth: 1,
          title: "Drawdown %",
          priceFormat: { type: "percent" },
        })
        .setData(line(time, drawdown.map((d) => d * 100)));
    },
    [time, drawdown],
    height,
  );
  return <div ref={ref} className="chart" style={{ height }} />;
}

/** A single equity line, e.g. the stitched out-of-sample curve of an optimization. */
export function LineChart({ points, title, height = 260 }: { points: [number, number][]; title: string; height?: number }) {
  const ref = useChart(
    (chart) => {
      chart
        .addSeries(LineSeries, { color: "#2563eb", lineWidth: 2, title })
        .setData(points.map(([t, v]) => ({ time: t as UTCTimestamp, value: v })));
    },
    [points, title],
    height,
  );
  return <div ref={ref} className="chart" style={{ height }} />;
}
