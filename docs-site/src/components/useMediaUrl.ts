import useBaseUrl from '@docusaurus/useBaseUrl';
import useDocusaurusContext from '@docusaurus/useDocusaurusContext';

// Media under static/ that another docs track serves with the same bytes is linked
// from there, so /next/ and /dev/ don't carry their own copy.
// Everything else resolves under this build's base, as useBaseUrl does.
export default function useMediaUrl(path: string): string {
  const {siteConfig} = useDocusaurusContext();
  const local = useBaseUrl(path);
  const {sharedMedia = {}} = siteConfig.customFields as {sharedMedia?: Record<string, string>};
  const key = path.replace(/^\//, '');
  return sharedMedia[key] ? `${sharedMedia[key]}${key}` : local;
}
