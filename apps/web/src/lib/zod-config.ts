import { z } from "zod"

// Zod 4 probes `new Function` to decide whether to JIT-compile validators. Under the strict
// CSP (script-src 'self', no 'unsafe-eval'; ADR-019) that probe is reported as a CSP
// violation even though Zod catches it, so run Zod in its interpreted (jitless) mode.
z.config({ jitless: true })
