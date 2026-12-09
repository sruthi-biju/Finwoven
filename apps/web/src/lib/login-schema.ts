import "./zod-config"

import { z } from "zod"

export const loginSchema = z.object({
  username: z
    .string()
    .trim()
    .min(3, "Enter your username (at least 3 characters).")
    .max(64, "Usernames are at most 64 characters."),
  password: z.string().min(1, "Enter your password.").max(256, "Password is too long."),
})

export type LoginValues = z.infer<typeof loginSchema>
