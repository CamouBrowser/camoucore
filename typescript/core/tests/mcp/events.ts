/** A live view's event stream, read as its viewer page reads it. */
export interface LiveEvent {
	event: string;
	data: string;
}

export interface EventStream {
	/** The response's headers. */
	headers: Headers;
	/**
	 * The next event, failing if none comes within `ms`, or with "ended" once
	 * the server has ended the stream.
	 */
	next(ms?: number): Promise<LiveEvent>;
	/** Reads events until one satisfies `matches`, and returns it. */
	until(
		matches: (event: LiveEvent) => boolean,
		ms?: number,
	): Promise<LiveEvent>;
	close(): void;
}

export async function events(url: string): Promise<EventStream> {
	const abort = new AbortController();
	// As a browser's EventSource asks: gzip if the server sends it.
	const response = await fetch(url, {
		signal: abort.signal,
		headers: { "Accept-Encoding": "gzip" },
	});
	if (response.status !== 200 || !response.body) {
		throw new Error(`${url} answered ${response.status}`);
	}
	const reader = response.body.getReader();
	const decoder = new TextDecoder();
	let buffer = "";
	let done = false;

	async function read(): Promise<LiveEvent | undefined> {
		for (;;) {
			const end = buffer.indexOf("\n\n");
			if (end >= 0) {
				const block = buffer.slice(0, end);
				buffer = buffer.slice(end + 2);
				return {
					event: /^event: (.*)$/m.exec(block)?.[1] ?? "message",
					data: /^data:? ?(.*)$/m.exec(block)?.[1] ?? "",
				};
			}
			if (done) return undefined;
			const chunk = await reader.read();
			if (chunk.done) done = true;
			else buffer += decoder.decode(chunk.value, { stream: true });
		}
	}

	// One read at a time, kept across a timeout, so a later call gets its event.
	let reading: Promise<LiveEvent | undefined> | undefined;
	const names: string[] = [];
	async function next(ms = 10_000): Promise<LiveEvent> {
		reading ??= read().finally(() => {
			reading = undefined;
		});
		let timer: NodeJS.Timeout | undefined;
		const timeout = new Promise<never>((_, reject) => {
			timer = setTimeout(
				() =>
					reject(
						new Error(
							`no event from ${url} in ${ms} ms, after ${names.join(", ") || "none"}`,
						),
					),
				ms,
			);
		});
		try {
			const event = await Promise.race([reading, timeout]);
			if (!event) throw new Error(`${url} ended`);
			names.push(event.event);
			return event;
		} finally {
			clearTimeout(timer);
		}
	}

	return {
		headers: response.headers,
		next,
		async until(matches, ms = 10_000) {
			const deadline = Date.now() + ms;
			for (;;) {
				const event = await next(Math.max(1, deadline - Date.now()));
				if (matches(event)) return event;
			}
		},
		close: () => abort.abort(),
	};
}
