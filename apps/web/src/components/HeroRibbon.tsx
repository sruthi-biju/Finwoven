import { Pause, Play } from "lucide-react"
import { useEffect, useRef, useState } from "react"

const VERTEX = `
  attribute vec3 surface;
  uniform float phase;
  uniform float aspect;
  varying vec2 uv;
  varying vec3 normal;
  varying vec3 position;

  void main() {
    uv = surface.xy;
    vec3 axis = normalize(vec3(0.88, 0.47, 0.21));
    vec3 side = normalize(vec3(-axis.y, axis.x, 0.0));
    vec3 depth = cross(axis, side);
    float camber = (uv.y - 0.5) * 0.74;
    float angle = uv.x * 7.2 + phase + surface.z * 2.87 + camber;
    vec3 radial = cos(angle) * side + sin(angle) * depth;
    vec3 tangent = -sin(angle) * side + cos(angle) * depth;
    float taper = 0.82 + 0.18 * sin(uv.x * 3.14159);
    float outerRadius = 0.78 - surface.z * 0.095;
    float radius = mix(0.18, outerRadius, uv.y) * taper;
    position = (uv.x * 3.8 - 1.91) * axis + radius * radial;
    vec3 across = (outerRadius - 0.18) * taper * radial + radius * 0.74 * tangent;
    normal = normalize(cross(axis * 3.8 + radius * 7.2 * tangent, across));

    vec2 screen = position.xy + vec2(0.14, -0.05);
    gl_Position = vec4(screen * vec2(1.68 / aspect, 1.68), -position.z * 0.38, 1.0 - position.z * 0.13);
  }
`;

const FRAGMENT = `
  precision mediump float;
  varying vec2 uv;
  varying vec3 normal;
  varying vec3 position;

  void main() {
    vec3 facing = normalize(normal) * (gl_FrontFacing ? 1.0 : -1.0);
    vec3 key = normalize(vec3(-0.52, 0.72, 0.69));
    vec3 viewer = normalize(vec3(0.0, 0.0, 3.8) - position);
    float diffuse = clamp(0.19 + dot(key, facing) * 0.9, 0.0, 1.0);
    float reflected = max(dot(normalize(key + viewer), facing), 0.0);
    float highlight = pow(reflected, 18.0);
    float rim = pow(1.0 - abs(dot(facing, viewer)), 2.3);
    float fibre = 0.96 + 0.045 * cos(uv.y * 216.0 + sin(uv.x * 17.0) * 0.7);
    float edge = pow(2.0 * abs(uv.y - 0.5), 20.0);
    vec3 green = mix(vec3(0.025, 0.28, 0.18), vec3(0.35, 0.93, 0.72), diffuse);
    green = green * fibre + highlight * vec3(0.38, 0.42, 0.41);
    green += (rim * 0.23 + edge * 0.11) * vec3(0.25, 0.70, 0.48);
    gl_FragColor = vec4(green, 1.0);
  }
`;

const TURN_TIME = 24000
const TAU = Math.PI * 2

function compile(gl: WebGLRenderingContext, type: number, source: string) {
  const shader = gl.createShader(type)
  if (!shader) return null
  gl.shaderSource(shader, source)
  gl.compileShader(shader)
  if (gl.getShaderParameter(shader, gl.COMPILE_STATUS)) return shader
  gl.deleteShader(shader)
  return null
}

/** Two continuous strips. The shader turns their cross section around the shared diagonal axis. */
function createRenderer(canvas: HTMLCanvasElement) {
  const gl = canvas.getContext("webgl", { alpha: true, antialias: true })
  if (!gl) return null

  const vertex = compile(gl, gl.VERTEX_SHADER, VERTEX)
  const fragment = compile(gl, gl.FRAGMENT_SHADER, FRAGMENT)
  // A lost context can return null on allocation despite the DOM declarations.
  const program = gl.createProgram() as WebGLProgram | null
  const buffer = gl.createBuffer() as WebGLBuffer | null
  const dispose = () => {
    gl.deleteBuffer(buffer)
    gl.deleteProgram(program)
    gl.deleteShader(vertex)
    gl.deleteShader(fragment)
  }
  if (!vertex || !fragment || !program || !buffer) {
    dispose()
    return null
  }

  gl.attachShader(program, vertex)
  gl.attachShader(program, fragment)
  gl.linkProgram(program)
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    dispose()
    return null
  }

  const segments = 160
  const bands = 10
  const stripLength = (segments + 1) * 2
  const stripCount = bands * 2
  const mesh = new Float32Array(stripLength * stripCount * 3)
  let offset = 0
  for (let ribbon = 0; ribbon < 2; ribbon++) {
    for (let band = 0; band < bands; band++) {
      for (let step = 0; step <= segments; step++) {
        const u = step / segments
        mesh.set([u, band / bands, ribbon, u, (band + 1) / bands, ribbon], offset)
        offset += 6
      }
    }
  }

  gl.useProgram(program)
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer)
  gl.bufferData(gl.ARRAY_BUFFER, mesh, gl.STATIC_DRAW)
  const surface = gl.getAttribLocation(program, "surface")
  gl.enableVertexAttribArray(surface)
  gl.vertexAttribPointer(surface, 3, gl.FLOAT, false, 0, 0)
  const phase = gl.getUniformLocation(program, "phase")
  const aspect = gl.getUniformLocation(program, "aspect")
  gl.enable(gl.DEPTH_TEST)
  gl.clearColor(0, 0, 0, 0)

  return {
    draw(angle: number) {
      if (!canvas.height || gl.isContextLost()) return
      gl.viewport(0, 0, canvas.width, canvas.height)
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT)
      gl.uniform1f(phase, angle)
      gl.uniform1f(aspect, canvas.width / canvas.height)
      for (let strip = 0; strip < stripCount; strip++) {
        gl.drawArrays(gl.TRIANGLE_STRIP, strip * stripLength, stripLength)
      }
    },
    dispose,
  }
}

export function HeroRibbon() {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const control = useRef<((pause: boolean) => void) | null>(null)
  const [reduced, setReduced] = useState(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches)
  const [ready, setReady] = useState(false)
  const [paused, setPaused] = useState(false)

  useEffect(() => {
    const preference = window.matchMedia("(prefers-reduced-motion: reduce)")
    const onChange = (event: MediaQueryListEvent) => {
      setReady(false)
      setReduced(event.matches)
    }
    preference.addEventListener("change", onChange)
    return () => { preference.removeEventListener("change", onChange) }
  }, [])

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas || reduced) return
    const renderer = createRenderer(canvas)
    if (!renderer) return

    let frame = 0
    let last = 0
    let angle = -0.42
    let inView = !("IntersectionObserver" in window)
    let isPaused = false
    let lost = false

    function tick(now: number) {
      if (last) angle = (angle + ((now - last) / TURN_TIME) * TAU) % TAU
      renderer?.draw(angle)
      last = now
      frame = requestAnimationFrame(tick)
    }

    function sync() {
      if (inView && !document.hidden && !isPaused && !lost) {
        if (!frame) frame = requestAnimationFrame(tick)
      } else {
        cancelAnimationFrame(frame)
        frame = 0
        last = 0
      }
    }

    function resize() {
      if (!canvas) return
      const ratio = Math.min(1.5, window.devicePixelRatio || 1)
      canvas.width = Math.max(1, Math.round(canvas.clientWidth * ratio))
      canvas.height = Math.max(1, Math.round(canvas.clientHeight * ratio))
      renderer?.draw(angle)
    }

    function contextLost() {
      lost = true
      setReady(false)
      sync()
    }

    const size = new ResizeObserver(resize)
    size.observe(canvas)
    const visibility = "IntersectionObserver" in window ? new IntersectionObserver(([entry]) => {
      inView = entry?.isIntersecting ?? false
      sync()
    }) : null
    visibility?.observe(canvas)
    document.addEventListener("visibilitychange", sync)
    canvas.addEventListener("webglcontextlost", contextLost)
    control.current = (pause) => {
      isPaused = pause
      sync()
    }
    resize()
    setReady(true)
    sync()

    return () => {
      cancelAnimationFrame(frame)
      control.current = null
      size.disconnect()
      visibility?.disconnect()
      document.removeEventListener("visibilitychange", sync)
      canvas.removeEventListener("webglcontextlost", contextLost)
      renderer.dispose()
    }
  }, [reduced])

  useEffect(() => { control.current?.(paused) }, [paused, reduced])

  return (
    <>
      <canvas ref={canvasRef} className="fw-hero-ribbon" aria-hidden="true" data-ribbon-ready={ready && !reduced ? "" : undefined} />
      {ready && !reduced && (
        <button
          type="button"
          aria-label={paused ? "Play ribbon animation" : "Pause ribbon animation"}
          title={paused ? "Play ribbon animation" : "Pause ribbon animation"}
          className="absolute right-4 bottom-4 z-10 grid size-10 place-items-center rounded-full border border-emerald-100/35 bg-[#06251b] text-emerald-50 transition-colors hover:bg-[#0a4934] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-200 sm:right-6 sm:bottom-6"
          onClick={() => { setPaused((value) => !value) }}
        >
          {paused ? <Play aria-hidden className="size-4" /> : <Pause aria-hidden className="size-4" />}
        </button>
      )}
    </>
  )
}
