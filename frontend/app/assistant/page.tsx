import type { Metadata } from "next";
import { Question } from "@/components/ui";
import { Chat } from "./chat";

export const metadata: Metadata = { title: "Ask the data" };

export default function Page() {
  return (
    <>
      <Question
        question="Ask the data"
        answer="Ask about trips, air quality, the exchange rate or how the data was built. The assistant looks up every number in the warehouse and every definition in the project documentation, and lists what it used under each answer."
      />
      <Chat />
    </>
  );
}
