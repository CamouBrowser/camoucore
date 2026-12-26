/**
 * Public API. Mirrors python/camoucat/src/__init__.py (Camoucat, NewBrowser,
 * NewContext, their Async* twins, DefaultAddons, launch_options), plus the
 * package-management and server helpers the TS port has always exported.
 */
// First: fail with the Node.js floor before any module needs it.
import "./node-floor.js";

export { VirtualDisplay } from "../../core/src/virtdisplay.js";
export { attach } from "./_humanize_playwright.js";
export type { DefaultAddon } from "./addons.js";
export { DefaultAddons } from "./addons.js";
export {
	AsyncCamoucat,
	AsyncCamoufox,
	AsyncNewBrowser,
	AsyncNewContext,
} from "./async_api.js";
export {
	AccountSuspended,
	BuildNotAllowlisted,
	CapabilityMismatch,
	EgressUnavailable,
	GpuLimitReached,
	GpuUnavailable,
	InvalidRequest,
	LeaseLimitReached,
	LeaseRefused,
	NotSignedIn,
	PlanRequired,
	ProClockSkew,
	ProError,
	ProfileMismatch,
	ProNotLaunched,
	ProUnavailable,
	RateLimited,
	StatePoolSealed,
	TargetUnavailable,
	TopupRequired,
	WAITLIST,
	WalletEmpty,
} from "./exceptions.js";
export {
	generateContextFingerprint,
	getRandomPreset,
	loadPresets,
	Screen,
} from "./fingerprints.js";
export {
	cursory,
	type HumanizeSetting,
	type MyuriOptions,
	myuri,
	raw,
} from "./humanize.js";
export {
	type Managed,
	ProxyDimension,
	ProxyNetwork,
	ProxyProvider,
	ProxyType,
} from "./managed.js";
export {
	findInstalledVersion,
	listInstalled,
	printTree,
} from "./multiversion.js";
export { Camera, camera } from "./page_camera.js";
export { INSTALL_DIR, OS_NAME } from "./paths.js";
export {
	CamoucatFetcher,
	CamoufoxFetcher,
	installedVerStr,
	RepoConfig,
} from "./pkgman.js";
export type { LeaseRequest, ProSession } from "./pro.js";
export { PRODUCT } from "./product.js";
/**
 * NewBrowser takes `passthrough: true`: Camoucat launches as this machine, with
 * no fingerprint injected. The MCP server opens a passthrough session only on a
 * launcher that says so (core/src/mcp/server.ts, Launcher.PASSTHROUGH).
 */
export const PASSTHROUGH = true;
export {
	listProxies,
	listStatics,
	type NamedStatic,
	type ProxyOption,
	type ProxyProduct,
	proxyTargets,
	releaseStatic,
	type Targeting,
} from "./proxies.js";
export { type LaunchServerOptions, launchServer } from "./server.js";
export {
	Camoucat,
	Camoufox,
	type Headless,
	NewBrowser,
	type NewBrowserOptions,
	NewContext,
	type NewContextOptions,
} from "./sync_api.js";
export {
	type LaunchOptions,
	launchOptions,
	launchOptions as launch_options,
} from "./utils.js";
export { FallbackWarning, LeakWarning } from "./warnings.js";
