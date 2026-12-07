import Link from "next/link";

export default function HomePage() {
  return (
    <main className="marketing">
      <p className="tiny">Subscription software for shops that sell online</p>
      <h1>One desk for customer chats and orders.</h1>
      <p className="lede">
        Connect a business, add the real catalog, and let the assistant answer from your prices,
        stock, and delivery rules. This local build is a prototype, not a live commercial launch.
      </p>
      <div className="actions">
        <Link className="button" href="/register">Create an account</Link>
        <Link className="button-secondary" href="/login">Sign in</Link>
      </div>
    </main>
  );
}
