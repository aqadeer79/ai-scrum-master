"use client";

import { useCallback, useEffect, useState } from "react";
import type { MemberSummary, SignedIn } from "@/contracts";
import { listMembers, signIn } from "@/lib/api";
import { ROLE_NAMES } from "@/lib/format";
import { Problem } from "./ui";
import { Workspace } from "./workspace";

const REMEMBERED = "scrum-master-session";

/** Sign-in for the demo team. Switching person signs in as them. */
export function App() {
  const [members, setMembers] = useState<MemberSummary[]>([]);
  const [session, setSession] = useState<SignedIn | null>(null);
  const [ready, setReady] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    async function load() {
      try {
        const found = await listMembers();
        if (current) setMembers(found);
      } catch (error) {
        if (current) setProblem(String((error as Error).message));
      }
      const remembered = sessionStorage.getItem(REMEMBERED);
      if (current) {
        if (remembered) setSession(JSON.parse(remembered) as SignedIn);
        setReady(true);
      }
    }
    void load();
    return () => {
      current = false;
    };
  }, []);

  const enter = useCallback(async (memberId: string) => {
    setProblem(null);
    try {
      const next = await signIn(memberId);
      sessionStorage.setItem(REMEMBERED, JSON.stringify(next));
      setSession(next);
    } catch (error) {
      setProblem(String((error as Error).message));
    }
  }, []);

  const leave = useCallback(() => {
    sessionStorage.removeItem(REMEMBERED);
    setSession(null);
  }, []);

  if (!ready) return null;
  if (session) {
    return (
      <Workspace
        key={session.member.member_id}
        session={session}
        members={members}
        onSwitch={enter}
        onSignOut={leave}
      />
    );
  }
  return (
    <main className="night min-h-full">
      <div className="mx-auto flex min-h-dvh max-w-md flex-col justify-center gap-6 p-6">
        <div>
          <h1 className="text-3xl font-semibold">AI Scrum Master</h1>
          <p className="mt-1 text-muted">
            Choose who you are. This is a demo team, so there is no password.
          </p>
        </div>
        {problem && <Problem>{problem}</Problem>}
        <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
          {members.map((member) => (
            <li key={member.member_id}>
              <button
                type="button"
                className="flex w-full items-center justify-between px-4 py-3 text-left hover:bg-sunken"
                onClick={() => void enter(member.member_id)}
              >
                <span className="font-medium">{member.display_name}</span>
                <span className="text-sm text-muted">{ROLE_NAMES[member.role]}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </main>
  );
}
