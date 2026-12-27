import type { NextConfig } from 'next'

const config: NextConfig = {
  output: 'export',
  reactStrictMode: true,
  poweredByHeader: false,
  devIndicators: false,
  // The briefing for AI assistants is the AGENTS.md in the repository root.
  agentRules: false,
  experimental: { agentUpgrade: false },
  // File events do not cross the Windows/macOS mount of docker-compose.dev.yml.
  watchOptions: process.env.DEV_POLLING ? { pollIntervalMs: 1000 } : undefined,
}

export default config
