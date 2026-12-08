import { twMerge, type ClassNameValue } from "tailwind-merge"

// shadcn's `cn` helper. tailwind-merge already joins and skips falsy values, so clsx is not needed.
export function cn(...inputs: ClassNameValue[]): string {
  return twMerge(...inputs)
}
