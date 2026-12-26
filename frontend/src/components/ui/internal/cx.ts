export function cx(...parts: Array<string | number | false | null | undefined>): string {
  return parts.filter((part) => typeof part === 'string' && part.length > 0).join(' ');
}
