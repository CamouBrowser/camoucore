/**
 * Per-channel humanized input, run by the driver, never by the browser: this
 * launcher's binding of core/src/launcher/humanize.ts, whose comment says what
 * each setting does. The TypeScript twin of python/camouwolf/src/humanize.py.
 *
 *     import { Camouwolf, myuri, raw } from "camouwolf";
 *
 *     await Camouwolf({ humanize: true });          // myuri on every channel
 *     await Camouwolf({
 *       humanize: {
 *         mouse: myuri({ move: myMove }),
 *         scroll: raw(),
 *         settings: { typing: { wpm: 70 } },
 *         seed: 1234,
 *       },
 *     });
 */

import { Humanizer } from "../../core/src/launcher/humanize.js";
import { PRODUCT } from "./product.js";
import { loadWarnings } from "./warnings.js";

export {
	CHANNEL_PARTS,
	CHANNELS,
	type Channel,
	cursory,
	type Engine,
	type Humanize,
	Humanizer,
	type HumanizeSetting,
	type MyuriOptions,
	myuri,
	raw,
} from "../../core/src/launcher/humanize.js";

export const HUMANIZE = new Humanizer(PRODUCT, () => loadWarnings());

export const { normalize, drivenChannels } = HUMANIZE;
