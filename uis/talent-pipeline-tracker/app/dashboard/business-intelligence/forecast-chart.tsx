"use client";

import { useState } from "react";
import rows from "./forecast-backtest.json";

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", currencyDisplay: "code" });
const month = new Intl.DateTimeFormat("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
const label = (value: string) => month.format(new Date(`${value}-01T12:00:00Z`));
const min = Math.floor(Math.min(...rows.flatMap((row) => [row.actual, row.low])) / 100000) * 100000;
const max = Math.ceil(Math.max(...rows.flatMap((row) => [row.actual, row.high])) / 100000) * 100000;
const x = (index: number) => 1000 * index / (rows.length - 1);
const y = (value: number) => 220 - 220 * (value - min) / (max - min);
const ticks = Array.from({ length: (max - min) / 100000 + 1 }, (_, i) => min + i * 100000);
const points = (key: "actual" | "forecast" | "low" | "high") => rows.map((row, i) => `${x(i)},${y(row[key])}`);
const region = [...points("high"), ...points("low").reverse()].join(" ");

export default function ForecastChart() {
  const [active, setActive] = useState<number | null>(null);
  const row = active === null ? null : rows[active];
  return <div className="mt-4">
    <div className="mb-4 flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
      <span className="font-semibold text-[#5a1f2b]">● Actual sales</span>
      <span className="font-semibold text-blue-800">● Forecast sales</span>
      <span className="text-gray-600">■ P10–P90 variability</span>
    </div>
    <div className="relative grid h-64 grid-cols-[5rem_minmax(0,1fr)] pt-3">
      <div className="relative text-right text-xs text-gray-600">{ticks.map((tick) => <span key={tick} className="absolute right-2 -translate-y-1/2 whitespace-nowrap" style={{ top: `${100 * y(tick) / 220}%` }}>USD {tick / 1000}k</span>)}</div>
      <div className="relative">
        <svg viewBox="0 0 1000 220" preserveAspectRatio="none" className="absolute inset-0 h-full w-full overflow-visible" role="img" aria-label="Monthly actual and forecast sales in US dollars">
          {ticks.map((tick) => <line key={tick} x1="0" x2="1000" y1={y(tick)} y2={y(tick)} stroke="#e5dfd6" vectorEffect="non-scaling-stroke" />)}
          <polygon points={region} fill="#dbeafe" />
          <polyline points={points("forecast").join(" ")} fill="none" stroke="#1e40af" strokeWidth="2" vectorEffect="non-scaling-stroke" />
          <polyline points={points("actual").join(" ")} fill="none" stroke="#762b3e" strokeWidth="2" vectorEffect="non-scaling-stroke" />
          {active !== null && row && <line x1={x(active)} x2={x(active)} y1={0} y2={220} stroke="#534b42" strokeDasharray="4 4" vectorEffect="non-scaling-stroke" />}
        </svg>
        <div className="absolute inset-0 flex" onPointerLeave={() => setActive(null)}>
          {rows.map((item, index) => <button key={item.month} type="button" className="h-full min-w-0 flex-1 focus-visible:outline-2 focus-visible:outline-blue-900" onPointerEnter={() => setActive(index)} onFocus={() => setActive(index)} onBlur={() => setActive(null)} onClick={() => setActive(index)} aria-label={`${label(item.month)}. Actual ${usd.format(item.actual)}. Forecast ${usd.format(item.forecast)}.`} />)}
        </div>
        {row && <div role="status" className="pointer-events-none absolute top-2 z-10 rounded-lg border bg-white px-3 py-2 text-xs shadow-sm" style={(active ?? 0) < rows.length / 2 ? { right: 4 } : { left: 4 }}>
          <strong>{label(row.month)}</strong>
          <p>Actual {usd.format(row.actual)}</p><p>Forecast {usd.format(row.forecast)}</p>
          <p>Range {usd.format(row.low)} to {usd.format(row.high)}</p>
        </div>}
      </div>
    </div>
    <div className="ml-20 mt-2 flex justify-between text-xs text-gray-600"><span>Jan 2024</span><span>Jul 2024</span><span>Jan 2025</span><span>Jul 2025</span><span>Dec 2025</span></div>
  </div>;
}
