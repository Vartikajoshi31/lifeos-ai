import Link from "next/link";

export default function HomePage() {
  return (
    <main className="mx-auto flex min-h-screen max-w-2xl flex-col justify-center gap-6 px-6">
      <div>
        <h1 className="text-3xl font-semibold tracking-tight">LifeOS AI</h1>
        <p className="mt-2 text-sm text-neutral-500">
          An autonomous personal operations agent. Phase 0: accounts and
          infrastructure only — goal execution lands in later phases.
        </p>
      </div>
      <div className="flex gap-3">
        <Link
          className="rounded-md bg-neutral-900 px-4 py-2 text-sm font-medium text-white hover:bg-neutral-700"
          href="/login"
        >
          Sign in
        </Link>
        <Link
          className="rounded-md border border-neutral-300 px-4 py-2 text-sm font-medium hover:bg-neutral-100"
          href="/dashboard"
        >
          Dashboard
        </Link>
      </div>
    </main>
  );
}
