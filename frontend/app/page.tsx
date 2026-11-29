import { Shell } from "@/components/shell";
import StartInvestigation from "@/components/start-investigation";

export default function Home() {
  return (
    <Shell>
      <main id="main" className="workspace home-workspace">
        <div className="page-intro">
          <div className="eyebrow">SUPPORT → ENGINEERING</div>
          <h1>
            From reported symptom
            <br />
            to reproducible evidence.
          </h1>
          <p className="intro-description">
            A focused team of AI investigators connects customer context,
            <br className="desktop-break" /> source history and real checkout
            experiments. You make the final call.
          </p>
        </div>
        <div className="start-layout">
          <div>
            <StartInvestigation />
          </div>
          <aside className="start-aside">
            <span className="eyebrow">THE INVESTIGATION WORKFLOW</span>
            <h2>
              Four perspectives.
              <br />
              One defensible handoff.
            </h2>
            <ol className="workflow-preview">
              {[
                [
                  "01",
                  "Support Investigator",
                  "Retrieves tickets, payment records and applicable policy.",
                ],
                [
                  "02",
                  "Repository Investigator",
                  "Examines read-only, release-pinned source and history.",
                ],
                [
                  "03",
                  "Reproduction Agent",
                  "Chooses and executes real checkout API experiments.",
                ],
                [
                  "04",
                  "Evidence Verifier",
                  "Challenges claims and independently checks a fresh replay.",
                ],
              ].map(([number, title, description]) => (
                <li key={number}>
                  <span className="workflow-number">{number}</span>
                  <div>
                    <h3>{title}</h3>
                    <p>{description}</p>
                  </div>
                </li>
              ))}
            </ol>
            <div className="human-gate">
              <span aria-hidden="true">◇</span>
              <div>
                <strong>Human approval is the final gate.</strong>
                <p>
                  A verified draft becomes a synthetic engineering case only
                  after your review.
                </p>
              </div>
            </div>
            <p className="aside-footnote">
              This describes the workflow. No investigation has executed on this
              page. Models select their own permitted tools and arguments.
            </p>
          </aside>
        </div>
      </main>
    </Shell>
  );
}
