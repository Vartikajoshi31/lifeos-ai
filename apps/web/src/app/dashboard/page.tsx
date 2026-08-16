"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { ApiError, api, type User } from "@/lib/api";

export default function DashboardPage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .me()
      .then((value) => {
        if (!cancelled) setUser(value);
      })
      .catch((caught: unknown) => {
        if (cancelled) return;
        if (caught instanceof ApiError && caught.status === 401) {
          router.replace("/login");
          return;
        }
        setError("Could not load your profile.");
      });
    return () => {
      cancelled = true;
    };
  }, [router]);

  const onLogout = useCallback(async () => {
    await api.logout().catch(() => undefined);
    router.replace("/login");
  }, [router]);

  if (error) {
    return (
      <main className="mx-auto max-w-2xl px-6 py-16">
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      </main>
    );
  }

  if (!user) {
    return (
      <main className="mx-auto max-w-2xl px-6 py-16">
        <p className="text-sm text-neutral-500">Loading…</p>
      </main>
    );
  }

  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-6 px-6 py-16">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">
          {user.name ?? user.email}
        </h1>
        <p className="text-sm text-neutral-500">{user.email}</p>
      </div>

      <dl className="grid grid-cols-2 gap-2 text-sm">
        <dt className="text-neutral-500">Timezone</dt>
        <dd>{user.timezone}</dd>
        <dt className="text-neutral-500">Member since</dt>
        <dd>{new Date(user.created_at).toLocaleDateString()}</dd>
      </dl>

      <p className="text-sm text-neutral-500">
        Goals, runs and approvals arrive in the next phases.
      </p>

      <button
        className="w-fit rounded-md border border-neutral-300 px-4 py-2 text-sm font-medium hover:bg-neutral-100"
        type="button"
        onClick={onLogout}
      >
        Sign out
      </button>
    </main>
  );
}
