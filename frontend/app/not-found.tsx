import Link from "next/link";
import { Shell } from "@/components/shell";

export default function NotFound() {
  return (
    <Shell>
      <main id="main" className="workspace">
        <div className="page-intro">
          <span className="eyebrow">PAGE NOT FOUND</span>
          <h1>Let’s get you back to the evidence.</h1>
          <p className="muted">This route or investigation ID is not valid.</p>
        </div>
        <Link className="button primary" href="/">
          Open investigations
        </Link>
      </main>
    </Shell>
  );
}
