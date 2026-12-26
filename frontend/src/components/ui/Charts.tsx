import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent, PointerEvent as ReactPointerEvent, RefObject } from 'react';
import { cx } from './internal/cx';
import { EMPTY_VALUE, formatNumber } from '../../utils/format';

/* ==========================================================================
   Графики (SVG, адаптивные, цвета только из токенов --color-chart-*)
   ========================================================================== */

export type ChartColor = 'accent' | 'positive' | 'warning' | 'violet' | 'base';

const DEFAULT_PALETTE: ChartColor[] = ['accent', 'positive', 'warning', 'violet'];

const fallbackAxisFormat = (value: number) => formatNumber(value, { compact: true, maximumFractionDigits: 1 });
const fallbackValueFormat = (value: number) => formatNumber(value, { maximumFractionDigits: 2 });

function useMeasuredWidth<T extends HTMLElement>(fallback = 640): [RefObject<T>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(fallback);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const update = () => {
      const next = el.getBoundingClientRect().width;
      if (next > 0) setWidth(Math.round(next));
    };
    update();
    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined') {
      observer = new ResizeObserver(update);
      observer.observe(el);
    }
    window.addEventListener('resize', update);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', update);
    };
  }, []);

  return [ref, width];
}

function niceScale(minInput: number, maxInput: number, targetTicks = 4): { min: number; max: number; ticks: number[] } {
  const min = Math.min(0, minInput);
  let max = Math.max(0, maxInput);
  if (min === max) max = min + 1;

  const range = max - min;
  const rough = range / Math.max(1, targetTicks);
  const magnitude = Math.pow(10, Math.floor(Math.log10(rough)));
  const normalized = rough / magnitude;
  const stepFactor = normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 2.5 ? 2.5 : normalized <= 5 ? 5 : 10;
  const step = stepFactor * magnitude;

  const niceMin = Math.floor(min / step) * step;
  const niceMax = Math.ceil(max / step) * step;
  const count = Math.max(1, Math.round((niceMax - niceMin) / step));

  const ticks: number[] = [];
  for (let i = 0; i <= count; i += 1) {
    ticks.push(Number((niceMin + i * step).toPrecision(12)));
  }
  return { min: niceMin, max: niceMax, ticks };
}

/** Монотонная кубическая интерполяция (без выбросов за пределы данных) */
function buildSmoothPath(points: Array<{ x: number; y: number }>): string {
  const n = points.length;
  if (n === 0) return '';
  if (n === 1) return `M${points[0].x.toFixed(2)},${points[0].y.toFixed(2)}`;

  const dx: number[] = [];
  const slope: number[] = [];
  for (let i = 0; i < n - 1; i += 1) {
    dx[i] = points[i + 1].x - points[i].x;
    slope[i] = dx[i] === 0 ? 0 : (points[i + 1].y - points[i].y) / dx[i];
  }

  const tangent: number[] = new Array<number>(n).fill(0);
  tangent[0] = slope[0];
  tangent[n - 1] = slope[n - 2];
  for (let i = 1; i < n - 1; i += 1) {
    if (slope[i - 1] * slope[i] <= 0) {
      tangent[i] = 0;
    } else {
      const w1 = 2 * dx[i] + dx[i - 1];
      const w2 = dx[i] + 2 * dx[i - 1];
      tangent[i] = (w1 + w2) / (w1 / slope[i - 1] + w2 / slope[i]);
    }
  }

  let d = `M${points[0].x.toFixed(2)},${points[0].y.toFixed(2)}`;
  for (let i = 0; i < n - 1; i += 1) {
    const p0 = points[i];
    const p1 = points[i + 1];
    const h = dx[i];
    const c1x = p0.x + h / 3;
    const c1y = p0.y + (tangent[i] * h) / 3;
    const c2x = p1.x - h / 3;
    const c2y = p1.y - (tangent[i + 1] * h) / 3;
    d += ` C${c1x.toFixed(2)},${c1y.toFixed(2)} ${c2x.toFixed(2)},${c2y.toFixed(2)} ${p1.x.toFixed(2)},${p1.y.toFixed(2)}`;
  }
  return d;
}

function buildSegments(values: Array<number | null>, x: (i: number) => number, y: (v: number) => number) {
  const segments: Array<Array<{ x: number; y: number; index: number }>> = [];
  let current: Array<{ x: number; y: number; index: number }> = [];
  values.forEach((value, index) => {
    if (value === null || value === undefined || !Number.isFinite(value)) {
      if (current.length > 0) {
        segments.push(current);
        current = [];
      }
      return;
    }
    current.push({ x: x(index), y: y(value), index });
  });
  if (current.length > 0) segments.push(current);
  return segments;
}

function useSafeId(): string {
  return useId().replace(/[^a-zA-Z0-9_-]/g, '');
}

/* ==========================================================================
   LineChart
   ========================================================================== */

export interface LineChartSeries {
  key: string;
  label: string;
  data: Array<number | null>;
  /** Цвет серии; по умолчанию — из палитры или base для kind="base" */
  color?: ChartColor;
  /** base — пунктирная приглушённая линия (база сравнения) */
  kind?: 'line' | 'base';
  /** Заливка области под линией (по умолчанию true для первой обычной серии) */
  area?: boolean;
}

export interface LineChartProps {
  labels: string[];
  series: LineChartSeries[];
  /** Высота области графика в px (по умолчанию 280) */
  height?: number;
  formatValue?: (value: number) => string;
  formatAxis?: (value: number) => string;
  yTicks?: number;
  ariaLabel?: string;
  emptyText?: string;
  className?: string;
}

export function LineChart({
  labels,
  series,
  height = 280,
  formatValue = fallbackValueFormat,
  formatAxis = fallbackAxisFormat,
  yTicks = 4,
  ariaLabel = 'График динамики',
  emptyText = 'Нет данных за период',
  className,
}: LineChartProps) {
  const [containerRef, width] = useMeasuredWidth<HTMLDivElement>(660);
  const svgRef = useRef<SVGSVGElement>(null);
  const gradientBaseId = useSafeId();
  const [activeIndex, setActiveIndex] = useState<number | null>(null);

  const count = Math.max(labels.length, ...series.map((s) => s.data.length), 0);

  const resolvedSeries = useMemo(
    () =>
      series.map((s, index) => {
        const color: ChartColor = s.color ?? (s.kind === 'base' ? 'base' : DEFAULT_PALETTE[index % DEFAULT_PALETTE.length]);
        const area = s.area ?? (s.kind !== 'base' && index === 0);
        return { ...s, color, area };
      }),
    [series],
  );

  const numericValues = useMemo(() => {
    const result: number[] = [];
    resolvedSeries.forEach((s) => {
      s.data.forEach((v) => {
        if (typeof v === 'number' && Number.isFinite(v)) result.push(v);
      });
    });
    return result;
  }, [resolvedSeries]);

  const scale = useMemo(() => {
    if (numericValues.length === 0) return null;
    return niceScale(Math.min(...numericValues), Math.max(...numericValues), yTicks);
  }, [numericValues, yTicks]);

  const legendForAxis = Math.floor(width / 70); // сколько подписей оси X максимум
  const maxXLabels = Math.max(2, Math.min(width < 480 ? 4 : 7, legendForAxis));

  const plot = useMemo(() => {
    const padL = 54;
    const padR = 14;
    const padT = 14;
    const padB = 30;
    const plotW = Math.max(10, width - padL - padR);
    const plotH = Math.max(10, height - padT - padB);
    return { padL, padR, padT, padB, plotW, plotH };
  }, [height, width]);

  const xAt = useCallback(
    (index: number) => plot.padL + (count <= 1 ? plot.plotW / 2 : (index / (count - 1)) * plot.plotW),
    [count, plot],
  );
  const yAt = useCallback(
    (value: number) => {
      if (!scale) return plot.padT + plot.plotH;
      const ratio = (value - scale.min) / (scale.max - scale.min || 1);
      return plot.padT + plot.plotH - ratio * plot.plotH;
    },
    [plot, scale],
  );

  const handlePointer = useCallback(
    (event: ReactPointerEvent<SVGSVGElement>) => {
      if (count === 0) return;
      const svg = svgRef.current;
      if (!svg) return;
      const rect = svg.getBoundingClientRect();
      if (rect.width === 0) return;
      const relX = ((event.clientX - rect.left) / rect.width) * width;
      const ratio = (relX - plot.padL) / (plot.plotW || 1);
      const index = Math.round(ratio * (count - 1));
      setActiveIndex(Math.min(count - 1, Math.max(0, index)));
    },
    [count, plot.padL, plot.plotW, width],
  );

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (count === 0) return;
    if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
      event.preventDefault();
      setActiveIndex((prev) => {
        if (prev === null) return event.key === 'ArrowRight' ? 0 : count - 1;
        const delta = event.key === 'ArrowRight' ? 1 : -1;
        return Math.min(count - 1, Math.max(0, prev + delta));
      });
    } else if (event.key === 'Home') {
      event.preventDefault();
      setActiveIndex(0);
    } else if (event.key === 'End') {
      event.preventDefault();
      setActiveIndex(count - 1);
    } else if (event.key === 'Escape') {
      setActiveIndex(null);
    }
  };

  const hasData = numericValues.length > 0 && scale !== null;

  useEffect(() => {
    if (activeIndex !== null && activeIndex >= count) setActiveIndex(count > 0 ? count - 1 : null);
  }, [activeIndex, count]);

  if (!hasData || !scale) {
    return (
      <div className={cx('ui-chart', className)} ref={containerRef}>
        <div className="ui-chart__empty" style={{ height }}>
          {emptyText}
        </div>
      </div>
    );
  }

  const zeroY = yAt(Math.min(Math.max(0, scale.min), scale.max));
  const xLabelStep = Math.max(1, Math.ceil(count / maxXLabels));
  const xLabelList: number[] = [];
  for (let i = 0; i < count; i += xLabelStep) {
    if (i === count - 1 || count - 1 - i >= Math.max(1, xLabelStep * 0.6)) xLabelList.push(i);
  }
  if (count > 0 && xLabelList[xLabelList.length - 1] !== count - 1) xLabelList.push(count - 1);
  const xLabelIndexes = new Set<number>(xLabelList);

  const activeX = activeIndex !== null ? xAt(activeIndex) : null;
  const tooltipLeft = activeX !== null ? Math.min(Math.max(activeX, 108), Math.max(108, width - 108)) : 0;

  return (
    <div className={cx('ui-chart', className)} ref={containerRef}>
      <div className="ui-chart__legend" aria-hidden="true">
        {resolvedSeries.map((s) => (
          <span key={s.key} className="ui-chart__legend-item">
            <span className={cx('ui-chart__swatch', s.kind === 'base' && 'is-dashed', `chart-fill--${s.color}`)} />
            {s.label}
          </span>
        ))}
      </div>

      <div
        className="ui-chart__canvas"
        tabIndex={0}
        role="group"
        aria-label={`${ariaLabel}. Используйте стрелки влево и вправо, чтобы посмотреть значения по точкам.`}
        onKeyDown={onKeyDown}
        onFocus={() => setActiveIndex((prev) => (prev === null ? 0 : prev))}
        onBlur={() => setActiveIndex(null)}
      >
        <svg
          ref={svgRef}
          className="ui-chart__svg"
          width={width}
          height={height}
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label={ariaLabel}
          onPointerMove={handlePointer}
          onPointerDown={handlePointer}
          onPointerLeave={() => setActiveIndex(null)}
        >
          <defs>
            {resolvedSeries.map((s) => (
              <linearGradient key={s.key} id={`${gradientBaseId}-${s.key}`} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" className={`chart-stop--${s.color}`} stopOpacity="0.22" />
                <stop offset="100%" className={`chart-stop--${s.color}`} stopOpacity="0" />
              </linearGradient>
            ))}
          </defs>

          {/* Горизонтальная сетка и подписи оси Y */}
          {scale.ticks.map((tick) => {
            const ty = yAt(tick);
            return (
              <g key={tick}>
                <line className="ui-chart__grid" x1={plot.padL} x2={plot.padL + plot.plotW} y1={ty} y2={ty} />
                <text className="ui-chart__axis-text" x={plot.padL - 10} y={ty} textAnchor="end" dominantBaseline="middle">
                  {formatAxis(tick)}
                </text>
              </g>
            );
          })}

          {/* Область под линиями */}
          {resolvedSeries.map((s) =>
            s.area
              ? buildSegments(s.data, xAt, yAt).map((segment, segIndex) =>
                  segment.length > 1 ? (
                    <path
                      key={`${s.key}-area-${segIndex}`}
                      className="ui-chart__area"
                      d={`${buildSmoothPath(segment)} L${segment[segment.length - 1].x.toFixed(2)},${zeroY.toFixed(2)} L${segment[0].x.toFixed(2)},${zeroY.toFixed(2)} Z`}
                      fill={`url(#${gradientBaseId}-${s.key})`}
                    />
                  ) : null,
                )
              : null,
          )}

          {/* Линии */}
          {resolvedSeries.map((s) =>
            buildSegments(s.data, xAt, yAt).map((segment, segIndex) =>
              segment.length > 1 ? (
                <path
                  key={`${s.key}-line-${segIndex}`}
                  className={cx('ui-chart__line', `chart-stroke--${s.color}`, s.kind === 'base' && 'is-dashed')}
                  d={buildSmoothPath(segment)}
                />
              ) : (
                <circle
                  key={`${s.key}-dot-${segIndex}`}
                  className={`chart-stroke--${s.color} chart-fill-surface`}
                  cx={segment[0].x}
                  cy={segment[0].y}
                  r={3.5}
                  strokeWidth={2.5}
                />
              ),
            ),
          )}

          {/* Подписи оси X */}
          {labels.map((label, index) =>
            xLabelIndexes.has(index) && index < count ? (
              <text
                key={`${label}-${index}`}
                className="ui-chart__axis-text"
                x={xAt(index)}
                y={height - 8}
                textAnchor={count === 1 ? 'middle' : index === 0 ? 'start' : index === count - 1 ? 'end' : 'middle'}
              >
                {label}
              </text>
            ) : null,
          )}

          {/* Вертикальная направляющая и активные точки */}
          {activeIndex !== null && activeX !== null ? (
            <g pointerEvents="none">
              <line className="ui-chart__guide" x1={activeX} x2={activeX} y1={plot.padT} y2={plot.padT + plot.plotH} />
              {resolvedSeries.map((s) => {
                const value = s.data[activeIndex];
                if (typeof value !== 'number' || !Number.isFinite(value)) return null;
                return (
                  <circle
                    key={s.key}
                    className={cx('ui-chart__point', `chart-stroke--${s.color}`)}
                    cx={activeX}
                    cy={yAt(value)}
                    r={4.5}
                    strokeWidth={2.5}
                  />
                );
              })}
            </g>
          ) : null}
        </svg>

        {activeIndex !== null ? (
          <div className="ui-chart-tooltip" style={{ left: tooltipLeft, top: plot.padT }} role="status">
            <div className="ui-chart-tooltip__title">{labels[activeIndex] ?? `Точка ${activeIndex + 1}`}</div>
            <ul className="ui-chart-tooltip__rows">
              {resolvedSeries.map((s) => {
                const value = s.data[activeIndex];
                const text = typeof value === 'number' && Number.isFinite(value) ? formatValue(value) : EMPTY_VALUE;
                return (
                  <li key={s.key} className="ui-chart-tooltip__row">
                    <span className={cx('ui-chart-tooltip__dot', `chart-fill--${s.color}`)} aria-hidden="true" />
                    <span className="ui-chart-tooltip__name">{s.label}</span>
                    <span className="ui-chart-tooltip__value tabular">{text}</span>
                  </li>
                );
              })}
            </ul>
          </div>
        ) : null}
      </div>
    </div>
  );
}

/* ==========================================================================
   BarChart
   ========================================================================== */

export interface BarChartDatum {
  label: string;
  value: number | null;
}

export interface BarChartProps {
  data: BarChartDatum[];
  height?: number;
  color?: ChartColor;
  formatValue?: (value: number) => string;
  formatAxis?: (value: number) => string;
  ariaLabel?: string;
  emptyText?: string;
  className?: string;
}

export function BarChart({
  data,
  height = 260,
  color = 'accent',
  formatValue = fallbackValueFormat,
  formatAxis = fallbackAxisFormat,
  ariaLabel = 'Столбчатая диаграмма',
  emptyText = 'Нет данных за период',
  className,
}: BarChartProps) {
  const [containerRef, width] = useMeasuredWidth<HTMLDivElement>(640);
  const svgRef = useRef<SVGSVGElement>(null);
  const [activeIndex, setActiveIndex] = useState<number | null>(null);

  const values = useMemo(
    () => data.map((d) => d.value).filter((v): v is number => typeof v === 'number' && Number.isFinite(v)),
    [data],
  );

  const scale = useMemo(() => (values.length > 0 ? niceScale(Math.min(...values), Math.max(...values), 4) : null), [values]);

  const plot = useMemo(() => {
    const padL = 54;
    const padR = 10;
    const padT = 14;
    const padB = 30;
    return { padL, padR, padT, padB, plotW: Math.max(10, width - padL - padR), plotH: Math.max(10, height - padT - padB) };
  }, [height, width]);

  const count = data.length;
  const slot = plot.plotW / Math.max(1, count);
  const barWidth = Math.max(6, Math.min(40, slot * 0.56));

  const yAt = useCallback(
    (value: number) => {
      if (!scale) return plot.padT + plot.plotH;
      const ratio = (value - scale.min) / (scale.max - scale.min || 1);
      return plot.padT + plot.plotH - ratio * plot.plotH;
    },
    [plot, scale],
  );

  const handlePointer = useCallback(
    (event: ReactPointerEvent<SVGSVGElement>) => {
      if (count === 0) return;
      const svg = svgRef.current;
      if (!svg) return;
      const rect = svg.getBoundingClientRect();
      if (rect.width === 0) return;
      const relX = ((event.clientX - rect.left) / rect.width) * width;
      const index = Math.floor((relX - plot.padL) / (slot || 1));
      setActiveIndex(Math.min(count - 1, Math.max(0, index)));
    },
    [count, plot.padL, slot, width],
  );

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (count === 0) return;
    if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
      event.preventDefault();
      setActiveIndex((prev) => {
        if (prev === null) return event.key === 'ArrowRight' ? 0 : count - 1;
        const delta = event.key === 'ArrowRight' ? 1 : -1;
        return Math.min(count - 1, Math.max(0, prev + delta));
      });
    } else if (event.key === 'Home') {
      event.preventDefault();
      setActiveIndex(0);
    } else if (event.key === 'End') {
      event.preventDefault();
      setActiveIndex(count - 1);
    } else if (event.key === 'Escape') {
      setActiveIndex(null);
    }
  };

  useEffect(() => {
    if (activeIndex !== null && activeIndex >= count) setActiveIndex(count > 0 ? count - 1 : null);
  }, [activeIndex, count]);

  if (!scale || values.length === 0) {
    return (
      <div className={cx('ui-chart', className)} ref={containerRef}>
        <div className="ui-chart__empty" style={{ height }}>
          {emptyText}
        </div>
      </div>
    );
  }

  const zeroY = yAt(Math.min(Math.max(0, scale.min), scale.max));
  const maxLabels = Math.max(2, Math.min(width < 480 ? 4 : 8, Math.floor(width / 64)));
  const labelStep = Math.max(1, Math.ceil(count / maxLabels));
  const activeDatum = activeIndex !== null ? data[activeIndex] : null;
  const activeX = activeIndex !== null ? plot.padL + slot * (activeIndex + 0.5) : 0;
  const tooltipLeft = Math.min(Math.max(activeX, 96), Math.max(96, width - 96));

  return (
    <div className={cx('ui-chart', className)} ref={containerRef}>
      <div
        className="ui-chart__canvas"
        tabIndex={0}
        role="group"
        aria-label={`${ariaLabel}. Используйте стрелки влево и вправо, чтобы посмотреть значения по столбцам.`}
        onKeyDown={onKeyDown}
        onFocus={() => setActiveIndex((prev) => (prev === null ? 0 : prev))}
        onBlur={() => setActiveIndex(null)}
      >
        <svg
          ref={svgRef}
          className="ui-chart__svg"
          width={width}
          height={height}
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label={ariaLabel}
          onPointerMove={handlePointer}
          onPointerDown={handlePointer}
          onPointerLeave={() => setActiveIndex(null)}
        >
          {scale.ticks.map((tick) => {
            const ty = yAt(tick);
            return (
              <g key={tick}>
                <line className="ui-chart__grid" x1={plot.padL} x2={plot.padL + plot.plotW} y1={ty} y2={ty} />
                <text className="ui-chart__axis-text" x={plot.padL - 10} y={ty} textAnchor="end" dominantBaseline="middle">
                  {formatAxis(tick)}
                </text>
              </g>
            );
          })}

          {data.map((datum, index) => {
            const centerX = plot.padL + slot * (index + 0.5);
            const isActive = index === activeIndex;
            const dimmed = activeIndex !== null && !isActive;
            const hasValue = typeof datum.value === 'number' && Number.isFinite(datum.value);
            if (!hasValue) return null;
            const valueY = yAt(datum.value as number);
            const top = Math.min(valueY, zeroY);
            const barHeight = Math.max(2, Math.abs(zeroY - valueY));
            return (
              <rect
                key={`${datum.label}-${index}`}
                className={cx('ui-chart__bar', `chart-fill--${color}`, isActive && 'is-active', dimmed && 'is-dimmed')}
                x={centerX - barWidth / 2}
                y={top}
                width={barWidth}
                height={barHeight}
                rx={Math.min(6, barWidth / 2)}
              />
            );
          })}

          {data.map((datum, index) =>
            index % labelStep === 0 || index === count - 1 ? (
              <text
                key={`label-${datum.label}-${index}`}
                className="ui-chart__axis-text"
                x={plot.padL + slot * (index + 0.5)}
                y={height - 8}
                textAnchor="middle"
              >
                {datum.label}
              </text>
            ) : null,
          )}
        </svg>

        {activeDatum ? (
          <div className="ui-chart-tooltip" style={{ left: tooltipLeft, top: plot.padT }} role="status">
            <div className="ui-chart-tooltip__title">{activeDatum.label}</div>
            <div className="ui-chart-tooltip__row">
              <span className={cx('ui-chart-tooltip__dot', `chart-fill--${color}`)} aria-hidden="true" />
              <span className="ui-chart-tooltip__name">Значение</span>
              <span className="ui-chart-tooltip__value tabular">
                {typeof activeDatum.value === 'number' && Number.isFinite(activeDatum.value)
                  ? formatValue(activeDatum.value)
                  : EMPTY_VALUE}
              </span>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}

/* ==========================================================================
   Sparkline — мини-график без осей
   ========================================================================== */

export interface SparklineProps {
  data: Array<number | null>;
  width?: number;
  height?: number;
  color?: ChartColor;
  ariaLabel?: string;
  className?: string;
}

export function Sparkline({ data, width = 96, height = 32, color = 'accent', ariaLabel = 'Динамика показателя', className }: SparklineProps) {
  const gradientId = useSafeId();
  const values = data.filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
  if (values.length === 0) {
    return (
      <svg className={cx('ui-sparkline', className)} width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Нет данных">
        <line className="ui-chart__grid" x1={4} x2={width - 4} y1={height / 2} y2={height / 2} />
      </svg>
    );
  }

  const padding = 4;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const x = (i: number) => padding + (data.length <= 1 ? (width - padding * 2) / 2 : (i / (data.length - 1)) * (width - padding * 2));
  const y = (v: number) => padding + (1 - (v - min) / span) * (height - padding * 2);

  const segments = buildSegments(data, x, y);
  const baseY = height - 1;

  return (
    <svg className={cx('ui-sparkline', className)} width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={ariaLabel}>
      <defs>
        <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" className={`chart-stop--${color}`} stopOpacity="0.24" />
          <stop offset="100%" className={`chart-stop--${color}`} stopOpacity="0" />
        </linearGradient>
      </defs>
      {segments.map((segment, index) =>
        segment.length > 1 ? (
          <g key={index}>
            <path
              className="ui-chart__area"
              d={`${buildSmoothPath(segment)} L${segment[segment.length - 1].x.toFixed(2)},${baseY} L${segment[0].x.toFixed(2)},${baseY} Z`}
              fill={`url(#${gradientId})`}
            />
            <path className={cx('ui-chart__line', `chart-stroke--${color}`)} d={buildSmoothPath(segment)} strokeWidth={2} />
          </g>
        ) : (
          <circle key={index} cx={segment[0].x} cy={segment[0].y} r={2} className={`chart-fill--${color}`} />
        ),
      )}
    </svg>
  );
}
