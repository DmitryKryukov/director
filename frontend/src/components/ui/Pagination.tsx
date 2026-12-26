import { CaretLeft, CaretRight } from '@phosphor-icons/react';
import { cx } from './internal/cx';
import { NBSP, formatNumber, pluralRu } from '../../utils/format';

export interface PaginationProps {
  /** Текущая страница, начиная с 1 */
  page: number;
  /** Всего страниц (≥ 1) */
  pageCount: number;
  /** Общее количество записей */
  total?: number;
  onPageChange: (page: number) => void;
  /** Склонения для названия записей: ['запись', 'записи', 'записей'] */
  itemForms?: readonly [string, string, string];
  className?: string;
}

type PageItem = number | 'ellipsis-start' | 'ellipsis-end';

function buildPages(page: number, pageCount: number): PageItem[] {
  if (pageCount <= 7) return Array.from({ length: pageCount }, (_, i) => i + 1);

  const pages: PageItem[] = [1];
  const left = Math.max(2, page - 1);
  const right = Math.min(pageCount - 1, page + 1);

  if (left > 2) pages.push('ellipsis-start');
  for (let p = left; p <= right; p += 1) pages.push(p);
  if (right < pageCount - 1) pages.push('ellipsis-end');
  pages.push(pageCount);
  return pages;
}

export function Pagination({
  page,
  pageCount,
  total,
  onPageChange,
  itemForms = ['запись', 'записи', 'записей'],
  className,
}: PaginationProps) {
  const safePageCount = Math.max(1, pageCount);
  const safePage = Math.min(Math.max(1, page), safePageCount);
  const pages = buildPages(safePage, safePageCount);
  const showControls = safePageCount > 1;
  const totalText =
    total !== undefined ? `Всего: ${formatNumber(total, { maximumFractionDigits: 0 })}${NBSP}${pluralRu(total, itemForms)}` : null;

  if (!showControls && !totalText) return null;

  return (
    <nav className={cx('ui-pagination', className)} aria-label="Пагинация">
      {totalText ? <span className="ui-pagination__total tabular">{totalText}</span> : <span />}
      {showControls ? (
        <div className="ui-pagination__controls">
          <button
            type="button"
            className="ui-icon-btn ui-icon-btn--secondary ui-icon-btn--s"
            aria-label="Предыдущая страница"
            disabled={safePage <= 1}
            onClick={() => onPageChange(safePage - 1)}
          >
            <CaretLeft size={16} weight="bold" aria-hidden="true" />
          </button>

          <ul className="ui-pagination__pages">
            {pages.map((item) =>
              typeof item === 'number' ? (
                <li key={item}>
                  <button
                    type="button"
                    className={cx('ui-pagination__page tabular', item === safePage && 'is-active')}
                    aria-current={item === safePage ? 'page' : undefined}
                    aria-label={`Страница ${item}`}
                    onClick={() => {
                      if (item !== safePage) onPageChange(item);
                    }}
                  >
                    {item}
                  </button>
                </li>
              ) : (
                <li key={item} className="ui-pagination__dots" aria-hidden="true">
                  …
                </li>
              ),
            )}
          </ul>

          <button
            type="button"
            className="ui-icon-btn ui-icon-btn--secondary ui-icon-btn--s"
            aria-label="Следующая страница"
            disabled={safePage >= safePageCount}
            onClick={() => onPageChange(safePage + 1)}
          >
            <CaretRight size={16} weight="bold" aria-hidden="true" />
          </button>

          <span className="ui-pagination__status tabular">
            Страница {safePage} из {safePageCount}
          </span>
        </div>
      ) : null}
    </nav>
  );
}
