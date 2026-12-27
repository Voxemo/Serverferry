export default function NotFound() {
  return (
    <main className="mx-auto max-w-md px-6 pt-[18vh]">
      <h1 className="font-display text-xl font-semibold">There is no page at this address</h1>
      <p className="mt-2 text-muted">The link may be cut off, or it belongs to a different tool.</p>
      <p className="mt-4">
        {/* A full load on purpose: the app keeps its place in the URL hash. */}
        {/* eslint-disable-next-line @next/next/no-html-link-for-pages */}
        <a className="font-medium text-link underline underline-offset-2" href="/">
          Open Serverferry
        </a>
      </p>
    </main>
  )
}
