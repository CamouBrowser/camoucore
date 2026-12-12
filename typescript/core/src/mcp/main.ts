#!/usr/bin/env node
/**
 * `node dist/core/src/mcp/main.js <launcher> [options]`: the MCP server for any
 * launcher module, named on the command line. Users run it through their
 * launcher instead (`npx camoucat mcp`).
 */
import { serve } from "./cli.js";

await serve(process.argv.slice(2));
