import { spawn, spawnSync } from "node:child_process"
import path from "node:path"
import { fileURLToPath } from "node:url"
import { tool } from "@opencode-ai/plugin"

const __filename = fileURLToPath(import.meta.url)
const __dirname = path.dirname(__filename)
const AUDIT_SCRIPT = path.join(__dirname, "scripts", "audit_codex.py")

const PYTHON_CANDIDATES = [
  { bin: "python3", args: [] },
  { bin: "python", args: [] },
  { bin: "py", args: ["-3"] },
  { bin: "py", args: [] }
]

function normalizeUrl(rawUrl) {
  const trimmed = String(rawUrl || "").trim()
  if (!trimmed) {
    throw new Error("URL is required")
  }

  const withScheme = /^https?:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`

  let parsed
  try {
    parsed = new URL(withScheme)
  } catch {
    throw new Error(`Invalid URL: ${rawUrl}`)
  }

  if (!parsed.hostname) {
    throw new Error(`Invalid URL: ${rawUrl}`)
  }

  return parsed.toString()
}

function resolvePythonCommand() {
  const fromEnv = (process.env.AUDIT_SEO_PYTHON || "").trim()
  if (fromEnv) {
    const probe = spawnSync(fromEnv, ["--version"], { encoding: "utf8" })
    if (!probe.error && probe.status === 0) {
      return { bin: fromEnv, args: [] }
    }
  }

  for (const candidate of PYTHON_CANDIDATES) {
    const probe = spawnSync(candidate.bin, [...candidate.args, "--version"], {
      encoding: "utf8"
    })
    if (!probe.error && probe.status === 0) {
      return candidate
    }
  }

  return null
}

function runCommand(bin, args, timeoutMs) {
  return new Promise((resolve, reject) => {
    const child = spawn(bin, args, {
      cwd: __dirname,
      stdio: ["ignore", "pipe", "pipe"]
    })

    let stdout = ""
    let stderr = ""
    let timedOut = false

    child.stdout.on("data", (chunk) => {
      stdout += String(chunk)
    })
    child.stderr.on("data", (chunk) => {
      stderr += String(chunk)
    })

    const timer = setTimeout(() => {
      timedOut = true
      child.kill("SIGTERM")
    }, timeoutMs)

    child.on("error", (err) => {
      clearTimeout(timer)
      reject(err)
    })

    child.on("close", (code) => {
      clearTimeout(timer)
      resolve({
        code,
        stdout: stdout.trim(),
        stderr: stderr.trim(),
        timedOut
      })
    })
  })
}

const plugin = async () => {
  return {
    tool: {
      audit_seo: tool({
        description:
          "Runs a GEO + SEO audit for a website URL and returns a prioritized report.",
        args: {
          url: tool.schema
            .string()
            .describe("Website URL to audit, e.g. https://example.com"),
          mode: tool.schema
            .enum(["quick", "full"])
            .optional()
            .describe("quick (homepage only) or full (multi-page)"),
          max_pages: tool.schema
            .number()
            .int()
            .min(1)
            .max(50)
            .optional()
            .describe("Maximum number of pages for full mode"),
          format: tool.schema
            .enum(["markdown", "json"])
            .optional()
            .describe("Response format")
        },
        async execute(args, context) {
          const mode = args.mode || "full"
          const format = args.format || "markdown"
          const normalizedUrl = normalizeUrl(args.url)
          const maxPages =
            typeof args.max_pages === "number"
              ? args.max_pages
              : mode === "quick"
                ? 1
                : 20

          context.metadata({
            title: `audit_seo: ${normalizedUrl}`,
            metadata: { mode, format, maxPages }
          })

          const python = resolvePythonCommand()
          if (!python) {
            return [
              "ERROR: Python 3.8+ is required but was not found.",
              "Install Python and/or set AUDIT_SEO_PYTHON with the interpreter path.",
              "Then run the audit again."
            ].join("\n")
          }

          const commandArgs = [
            ...python.args,
            AUDIT_SCRIPT,
            "--url",
            normalizedUrl,
            "--mode",
            mode,
            "--max-pages",
            String(maxPages),
            "--format",
            format
          ]

          const result = await runCommand(python.bin, commandArgs, 180000)

          if (result.timedOut) {
            return [
              `ERROR: Audit timed out for ${normalizedUrl}`,
              "Try mode=quick or lower max_pages."
            ].join("\n")
          }

          if (result.code !== 0) {
            const output = [
              `ERROR: audit_seo failed (exit ${result.code})`,
              result.stderr || "No stderr output",
              result.stdout || "No stdout output"
            ]
            return output.join("\n\n")
          }

          return result.stdout || "Audit completed, but no output was returned."
        }
      })
    }
  }
}

export default plugin
