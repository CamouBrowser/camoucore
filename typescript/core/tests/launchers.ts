/**
 * A launcher bound to core/src/launcher's pkgman and multiversion, its messages,
 * its virtual-gpu display and its CLI, as a real launcher binds them
 * (<launcher>/src/pkgman.ts, gpudisplay.ts, __main__.ts), for the tests: one per
 * engine, everything it reads and writes in a temporary directory. Twin of
 * python/core/tests/launchers.py.
 */
import * as fs from "node:fs";
import * as path from "node:path";
import { BrowserNotInstalled } from "../src/exceptions.js";
import { BrowserPins } from "../src/launcher/browser-pin.js";
import { BrowserUpdate, Cli } from "../src/launcher/cli.js";
import * as coreGpu from "../src/launcher/gpudisplay.js";
import * as core from "../src/launcher/pkgman.js";
import { LauncherWarnings } from "../src/launcher/warnings.js";
import { CHROMIUM, type Engine, FIREFOX, Product } from "../src/product.js";

export const REPOS_YML = `\
default:
  browser: Official

browsers:
  - repo: owner/browser, mirror/browser
    name: Official
    pattern: "{name}-{version}-{build}-{os}.{arch}.zip"
    versions:
      - python_library:
          min: "0.5.0"
          max: "1"
        browser:
          stable:
            min: "beta.19"
            max: "1"
`;

/** The releases a test serves for the default repository. */
export const API = "https://api.github.com/repos/owner/browser/releases";

export const CONSTRAINTS: core.Constraints = {
	MIN_VERSION: "alpha.1",
	MAX_VERSION: "1",
	PLAYWRIGHT_BROWSER_FLOORS: [[[1, 61], "beta.30"]],
	INTERFACE: 2,
	MIN_INTERFACE: 1,
};

export class NotInstalled extends BrowserNotInstalled {}

export const ENGINES: Array<[string, Engine]> = [
	["camoutestfox", FIREFOX],
	["camoutestwolf", CHROMIUM],
];

export type TestLauncher = ReturnType<typeof bind>;

/** The launcher `name` on `engine`: its data in tmp/<name>, its cache in tmp/cache. */
export function bind(tmp: string, name: string, engine: Engine) {
	const dataDir = path.join(tmp, name);
	fs.mkdirSync(dataDir);
	fs.writeFileSync(path.join(dataDir, "repos.yml"), REPOS_YML);
	const pinFile = path.join(dataDir, "browser-pin.json");
	fs.writeFileSync(pinFile, "{}");
	const defaultsFile = path.join(dataDir, `${name}.defaults.json`);
	fs.writeFileSync(defaultsFile, '{"headless": false}\n');
	// A launcher renamed from old<name>: what an install made under that name
	// has is still found.
	const product = new Product(
		name,
		name[0].toUpperCase() + name.slice(1),
		engine,
		[`old${name}`],
	);

	class RepoConfig extends core.RepoConfig {
		static dataDir = dataDir;
		// Inside the range REPOS_YML gives its constraints for.
		static libraryVersion = "0.5.0";
	}

	class Version extends core.Version {
		isSupported(): boolean {
			return pkgman.isSupported(this);
		}
	}

	const pins = new BrowserPins(
		product,
		pinFile,
		path.join(tmp, "project", "index.js"),
	);
	const pkgman: core.Pkgman = new core.Pkgman(
		product,
		{ ...CONSTRAINTS },
		pins,
		{
			notInstalled: NotInstalled,
			RepoConfig,
			Version,
			newFetcher: () => new Fetcher().init(),
		},
	);

	class Fetcher extends core.BrowserFetcher {
		get pkgman(): core.Pkgman {
			return pkgman;
		}
	}

	const root = path.join(tmp, "cache");
	pkgman.installDir = root;

	const messages = new LauncherWarnings(product, {
		loadOwn: () => ({}),
		installedVersion: () => pkgman.installedVerStr(),
		libraryVersion: "0.0.0",
	});
	const virtualGpu = new coreGpu.VirtualGpu(product, messages.loadWarnings);

	class GpuDisplay extends coreGpu.GpuDisplay {
		static override virtualGpu = virtualGpu;
	}

	class Update extends BrowserUpdate(Fetcher) {}

	const noHook = async (): Promise<never> => {
		throw new Error("a test reached a hook it did not set");
	};
	const cli = new Cli(pkgman, {
		libraryVersion: "0.5.0",
		update: Update,
		exampleVersion: "156.0.1-beta.33",
		browser: noHook,
		launchServer: noHook,
		virtualGpu: async () => virtualGpu,
		defaultsFile,
	});

	return {
		product,
		name,
		pkgman,
		multiversion: pkgman.multiversion,
		pins,
		pinFile,
		constraints: pkgman.constraints,
		RepoConfig,
		Version,
		Fetcher,
		root,
		home: path.join(tmp, "home"),
		messages,
		virtualGpu,
		GpuDisplay,
		Update,
		cli,
		defaultsFile,
	};
}
