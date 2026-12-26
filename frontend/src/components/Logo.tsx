import { cx } from './ui/internal/cx';

export interface LogoProps {
  /** Показывать словесную часть «Director» */
  showWordmark?: boolean;
  /** ink — нейтральный знак для шапки, accent — акцентный (для промо/витрины) */
  tone?: 'ink' | 'accent';
  size?: 'sm' | 'md';
  className?: string;
}

/**
 * Логотип Director: знак-стрелка + словоmark. По правилам логотип
 * размещается только в шапке; в шапке используется нейтральный (ink) вариант.
 */
export function Logo({ showWordmark = true, tone = 'ink', size = 'md', className }: LogoProps) {
  return (
    <span className={cx('logo', tone === 'accent' && 'logo--accent', size === 'sm' && 'logo--sm', className)}>
      <span className="logo__mark" aria-hidden="true">
        <svg viewBox="0 0 36 36" fill="none" focusable="false">
          <rect width="36" height="36" rx="10" className="logo__tile" />
          <path d="M11.5 24.5L24.5 11.5" className="logo__arrow" strokeWidth="3.4" strokeLinecap="round" />
          <path
            d="M15 11.5H24.5V21"
            className="logo__arrow"
            strokeWidth="3.4"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </span>
      {showWordmark ? <span className="logo__word">Director</span> : null}
    </span>
  );
}
