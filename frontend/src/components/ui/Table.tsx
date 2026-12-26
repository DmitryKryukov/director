import { useMemo, useState } from 'react';
import type { CSSProperties, ReactNode } from 'react';
import { ArrowsDownUp, CaretDown, CaretUp, Tray } from '@phosphor-icons/react';
import { cx } from './internal/cx';
import { EmptyState } from './Feedback';
import { Skeleton } from './Spinner';

export type SortDirection = 'asc' | 'desc';

export interface SortState {
  key: string;
  direction: SortDirection;
}

export interface TableColumn<T> {
  key: string;
  header: ReactNode;
  render?: (row: T, index: number) => ReactNode;
  /** Значение для сортировки (приоритетнее accessor) */
  sortValue?: (row: T) => string | number | null | undefined;
  /** Значение по умолчанию, если не задан render */
  accessor?: (row: T) => string | number | null | undefined;
  sortable?: boolean;
  align?: 'left' | 'center' | 'right';
  width?: string | number;
  headerTitle?: string;
}

export interface TableProps<T> {
  columns: Array<TableColumn<T>>;
  data: T[];
  rowKey: (row: T, index: number) => string;
  loading?: boolean;
  skeletonRows?: number;
  /** Содержимое пустого состояния; по умолчанию EmptyState */
  empty?: ReactNode;
  /** Контролируемая сортировка */
  sort?: SortState | null;
  onSortChange?: (sort: SortState) => void;
  /** Сортировка выполняется на сервере: клики по заголовкам меняют sort/onSortChange, данные не переупорядочиваются */
  manualSort?: boolean;
  defaultSort?: SortState | null;
  stickyHeader?: boolean;
  onRowClick?: (row: T) => void;
  /** Какие строки кликабельны (по умолчанию — все, если передан onRowClick) */
  rowClickable?: (row: T) => boolean;
  ariaLabel?: string;
  caption?: string;
  dense?: boolean;
  maxHeight?: number | string;
  className?: string;
}

/**
 * Таблица данных: сортировка по клику на заголовок (aria-sort), skeleton при загрузке,
 * пустое состояние, опциональный sticky-заголовок. Без разделительных линий:
 * строки группируются заливкой при наведении и отступами; на мобильных —
 * горизонтальная прокрутка внутри контейнера.
 */
export function Table<T>({
  columns,
  data,
  rowKey,
  loading = false,
  skeletonRows = 5,
  empty,
  sort,
  onSortChange,
  manualSort = false,
  defaultSort = null,
  stickyHeader = false,
  onRowClick,
  rowClickable,
  ariaLabel,
  caption,
  dense = false,
  maxHeight,
  className,
}: TableProps<T>) {
  const isControlled = sort !== undefined;
  const [internalSort, setInternalSort] = useState<SortState | null>(defaultSort);
  const activeSort = isControlled ? (sort ?? null) : internalSort;

  const handleSort = (column: TableColumn<T>) => {
    const nextDirection: SortDirection =
      activeSort?.key === column.key && activeSort.direction === 'asc' ? 'desc' : 'asc';
    const next: SortState = { key: column.key, direction: nextDirection };
    if (isControlled) {
      onSortChange?.(next);
    } else {
      setInternalSort(next);
      onSortChange?.(next);
    }
  };

  const sortedData = useMemo(() => {
    if (!activeSort || manualSort) return data;
    const column = columns.find((col) => col.key === activeSort.key);
    const getValue = column?.sortValue ?? column?.accessor;
    if (!column || !getValue) return data;

    const factor = activeSort.direction === 'asc' ? 1 : -1;
    return [...data].sort((a, b) => {
      const va = getValue(a);
      const vb = getValue(b);
      if (va === null || va === undefined || va === '') return vb === null || vb === undefined || vb === '' ? 0 : 1;
      if (vb === null || vb === undefined || vb === '') return -1;
      if (typeof va === 'number' && typeof vb === 'number') return (va - vb) * factor;
      return String(va).localeCompare(String(vb), 'ru', { numeric: true, sensitivity: 'base' }) * factor;
    });
  }, [activeSort, columns, data, manualSort]);

  const wrapStyle: CSSProperties | undefined = maxHeight !== undefined ? { maxHeight } : undefined;

  return (
    <div
      className={cx('ui-table-wrap', stickyHeader && 'ui-table-wrap--sticky', className)}
      style={wrapStyle}
      aria-busy={loading || undefined}
    >
      <table className={cx('ui-table', dense && 'ui-table--dense')} aria-label={ariaLabel}>
        {caption ? <caption className="visually-hidden">{caption}</caption> : null}
        <thead className="ui-table__head">
          <tr>
            {columns.map((column) => {
              const sortable = Boolean(column.sortable && (column.sortValue || column.accessor));
              const isActive = Boolean(sortable && activeSort?.key === column.key);
              const ariaSort = sortable ? (isActive ? (activeSort?.direction === 'asc' ? 'ascending' : 'descending') : 'none') : undefined;
              return (
                <th
                  key={column.key}
                  scope="col"
                  className={cx(
                    'ui-table__th',
                    column.align && column.align !== 'left' && `is-${column.align}`,
                    sortable && 'is-sortable',
                    isActive && 'is-sorted',
                  )}
                  style={column.width ? { width: column.width } : undefined}
                  aria-sort={ariaSort}
                >
                  {sortable ? (
                    <button
                      type="button"
                      className="ui-table__sort"
                      onClick={() => handleSort(column)}
                      title={column.headerTitle ?? 'Сортировать'}
                    >
                      <span className="ui-table__sort-label">{column.header}</span>
                      <span className="ui-table__sort-icon" aria-hidden="true">
                        {isActive ? (
                          activeSort?.direction === 'asc' ? (
                            <CaretUp size={12} weight="bold" />
                          ) : (
                            <CaretDown size={12} weight="bold" />
                          )
                        ) : (
                          <ArrowsDownUp size={12} weight="bold" />
                        )}
                      </span>
                    </button>
                  ) : (
                    <span className="ui-table__th-text" title={column.headerTitle}>
                      {column.header}
                    </span>
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {loading ? (
            Array.from({ length: skeletonRows }).map((_, rowIndex) => (
              <tr key={`skeleton-${rowIndex}`} className="ui-table__row ui-table__row--skeleton">
                {columns.map((column, colIndex) => (
                  <td
                    key={column.key}
                    className={cx('ui-table__td', column.align && column.align !== 'left' && `is-${column.align}`)}
                  >
                    <Skeleton
                      height={14}
                      width={colIndex === 0 ? '70%' : `${40 + ((rowIndex * 7 + colIndex * 13) % 35)}%`}
                      radius="var(--radius-full)"
                    />
                  </td>
                ))}
              </tr>
            ))
          ) : sortedData.length === 0 ? (
            <tr className="ui-table__row ui-table__row--empty">
              <td className="ui-table__td ui-table__td--empty" colSpan={columns.length}>
                {empty ?? (
                  <EmptyState
                    size="S"
                    icon={<Tray size={26} weight="regular" />}
                    title="Нет данных"
                    description="За выбранный период записей не найдено. Измените фильтры или период."
                  />
                )}
              </td>
            </tr>
          ) : (
            sortedData.map((row, index) => {
              const clickable = Boolean(onRowClick && (!rowClickable || rowClickable(row)));
              return (
                <tr
                  key={rowKey(row, index)}
                  className={cx('ui-table__row', clickable && 'is-clickable')}
                  onClick={clickable && onRowClick ? () => onRowClick(row) : undefined}
                  tabIndex={clickable ? 0 : undefined}
                  onKeyDown={
                    clickable && onRowClick
                      ? (event) => {
                          if (event.key === 'Enter' || event.key === ' ') {
                            event.preventDefault();
                            onRowClick(row);
                          }
                        }
                      : undefined
                  }
                >
                  {columns.map((column) => {
                    const raw = column.accessor ? column.accessor(row) : undefined;
                    return (
                      <td
                        key={column.key}
                        className={cx('ui-table__td', column.align && column.align !== 'left' && `is-${column.align}`)}
                      >
                        {column.render ? column.render(row, index) : raw !== undefined && raw !== null ? String(raw) : '—'}
                      </td>
                    );
                  })}
                </tr>
              );
            })
          )}
        </tbody>
      </table>
      {loading ? <span className="visually-hidden" role="status">Загрузка данных…</span> : null}
    </div>
  );
}
