// Take a snapshot before another pm.sendRequest can overwrite Newman's summary entry.
const fs = require("node:fs")
const querystring = require("node:querystring")
const newman = require(require.resolve("newman", { paths: [process.cwd()] }))
const options = JSON.parse(fs.readFileSync(0, "utf8"))
const visits = new Map()

const run = newman.run(options, (error, summary) => {
    if (error || !visits.size) {
        process.exitCode = 1
        return
    }
    for (const failure of summary.run.failures) {
        const visit = visits.get(failure.cursor.ref)
        if (!visit) throw Error("Failure outside an item")
        visit.failed = true
    }
    process.stdout.write(JSON.stringify([...visits.values()]))
})

run.on("beforeItem", (error, { cursor, item }) => {
    const { position, iteration, ref } = cursor
    visits.set(ref, { position, iteration, id: item.id, calls: [], assertions: 0 })
})

run.on("assertion", (error, { cursor, skipped }) => {
    const visit = visits.get(cursor.ref)
    if (!skipped) visit.assertions++
    if (error) visit.failed = true
})

run.on("exception", (error, { cursor }) => {
    visits.get(cursor.ref).failed = true
})

run.on("request", (error, { cursor, item, request, response, history }) => {
    const visit = visits.get(cursor.ref)
    if (error || !response) {
        visit.failed = true
        return
    }
    if (item.id === visit.id) visit.sent = true
    const hops = history.execution.data
    if (!hops.length) throw Error("Missing HTTP history")
    for (const hop of hops) {
        const { method, href } = hop.request
        const url = new URL(href)
        const body = request.body
        let sent = ""
        if (body && !body.disabled && method === request.method) {
            if (body.mode === "raw") sent = body.toString()
            else if (body.mode === "urlencoded") {
                // Newman groups repeated fields and escapes them according to RFC 3986.
                const form = Object.create(null)
                for (const field of body.urlencoded.all()) {
                    if (!field.disabled) (form[field.key] ??= []).push(field.value)
                }
                sent = querystring.stringify(form).replace(/[!'()*]/g, character =>
                    "%" + character.charCodeAt(0).toString(16).toUpperCase()
                )
            } else if (!body.isEmpty()) visit.unsupported = true
        }
        visit.calls.push({
            method, target: url.pathname + url.search, status: hop.response.statusCode,
            request_body: Buffer.from(sent).toString("base64"),
            answer_body: hop === hops.at(-1) ? response.stream.toString("base64") : ""
        })
    }
})
