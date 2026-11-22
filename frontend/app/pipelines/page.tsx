import type { Metadata } from "next";
import { Question } from "@/components/ui";
import { JobsBoard } from "./jobs-board";

export const metadata: Metadata = { title: "Data refresh" };

export default function Page() {
  return (
    <>
      <Question
        question="Data refresh"
        answer="Each refresh downloads new source data (Bronze), cleans it (Silver) and rebuilds the reporting tables (Gold). Months already downloaded are skipped, so a routine refresh only fetches what is new."
      />
      <JobsBoard />
    </>
  );
}
