/**
 * Camouwolf Pro: the lease a Pro build starts with, and the render farm GPU it
 * names. TypeScript twin of python/camouwolf/src/pro.py.
 *
 * A Pro build draws WebGL on a render farm GPU and on nothing else, and a page
 * may read the GPU as soon as there is a browser. So which one is settled
 * first: the identity claims a GPU the farm serves, the lease is minted for
 * that GPU, and only then is the browser started, with both files. Whatever is
 * missing on the way refuses the launch. The lease itself is
 * core/src/launcher/pro.ts, bound to this launcher here.
 */
import { ensureModel } from "../../core/src/browserforge-model.js";
import {
	LEASE_FILE_ENV,
	Lease,
	Pro,
	type ProBuild,
	readBuild as readBuildFile,
} from "../../core/src/launcher/pro.js";
import { LIBRARY_VERSION } from "./__version__.js";
import { GpuUnavailable, ValueError } from "./exceptions.js";
import { GpuDisplay } from "./gpudisplay.js";
import { buildFile } from "./pkgman.js";
import { PRODUCT } from "./product.js";
import { comparePyStr, pyRepr } from "./pycompat.js";
import { chromeGpus } from "./webgl.js";

/** The file a Pro build reads its GPU from, beside the lease's (LEASE_FILE_ENV). */
export const RENDER_FILE_ENV = "CAMOUWOLF_RENDER_FILE";

export const PRO = new Pro(PRODUCT, {
	libraryVersion: LIBRARY_VERSION,
	signIn: `set ${PRODUCT.envVar("PRO_KEY")}`,
	Lease,
});

/** The Pro build at `executable`, null for a standard one. */
export function readBuild(executable: string): ProBuild | null {
	return readBuildFile(buildFile(executable, "pro-build.json"));
}

/** Throw for an option that asks a Pro build to draw on this machine. */
export function refuseLocalRendering(
	rendering: string | null | undefined,
	passthrough: boolean | null | undefined,
	display: unknown,
): void {
	const asked =
		rendering === "host" || rendering === "spoofed"
			? `rendering=${pyRepr(rendering)}`
			: passthrough
				? "passthrough=True"
				: display instanceof GpuDisplay
					? "headless='virtual-gpu'"
					: null;
	if (asked) {
		throw new ValueError(
			`${asked} draws on this machine, and a Camouwolf Pro build draws on a render farm GPU only: ` +
				"it does not start without one. Leave the option out, or launch a standard build.",
		);
	}
}

/** The WebGL renderers the render farm serves, one of which the identity claims. */
export async function servedGpus(build: ProBuild): Promise<Set<string>> {
	const served = await PRO.servedGpus(build, "win");
	await ensureModel();
	if (!chromeGpus("win").some(([, renderer]) => served.has(renderer))) {
		throw new GpuUnavailable(
			"The render farm serves no GPU a Windows identity can claim now, and Camouwolf Pro draws on nothing else.",
		);
	}
	return served;
}

/** Throw ValueError unless the farm serves the GPU an identity claims. */
export function checkServed(
	renderer: string | null | undefined,
	served: ReadonlySet<string>,
): void {
	if (!renderer || !served.has(renderer)) {
		throw new ValueError(
			`The identity claims the GPU ${pyRepr(renderer ?? null)}, which the render farm does not serve. ` +
				`It serves: ${pyRepr([...served].sort(comparePyStr))}`,
		);
	}
}

/**
 * Mint the lease for the identity in `config`, on the GPU it claims, and
 * return the environment that gives the browser its two files.
 */
export async function takeLease(
	build: ProBuild,
	config: Record<string, any>,
): Promise<Record<string, string>> {
	const persona = [config["webGl:vendor"], config["webGl:renderer"]];
	const lease = await PRO.acquire(build, "win", null, { persona });
	const gpu = lease.grants.gpu;
	if (!lease.renderPath || gpu?.renderer !== persona[1]) {
		await lease.release("error");
		throw new GpuUnavailable(
			`The lease does not grant the render farm GPU the identity claims (${persona[1]}), ` +
				"and Camouwolf Pro draws on nothing else.",
		);
	}
	// The browser reads its GPU once, so a lease minted for it later, when the API
	// dropped this one, only keeps it running: a second GPU would stay unused.
	lease.request.gpu = false;
	return {
		[LEASE_FILE_ENV]: lease.path,
		[RENDER_FILE_ENV]: lease.renderPath,
	};
}
