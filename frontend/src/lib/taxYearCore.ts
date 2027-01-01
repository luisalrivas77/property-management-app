/** The active tax year: the largest supported year <= todayYear, else the largest supported
 * year, else todayYear when supportedYears is empty. */
export function activeTaxYear(todayYear: number, supportedYears: readonly number[]): number {
  if (supportedYears.length === 0) return todayYear;
  const earlier = supportedYears.filter((year) => year <= todayYear);
  return earlier.length > 0 ? Math.max(...earlier) : Math.max(...supportedYears);
}
