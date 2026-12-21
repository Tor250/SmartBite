export default function SkipLink({ contentId }: { contentId: string }) {
  return <a className="skip-link" href={`#${contentId}`}>Перейти к содержимому</a>;
}
