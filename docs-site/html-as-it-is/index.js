// WHY: Docusaurus and html-webpack-plugin both load html-minifier-terser, whose newest release (8.0.0)
// has five open high advisories and no fix. Pages go out as they were rendered instead, so the
// package isn't installed at all. Docusaurus' own SKIP_HTML_MINIFICATION does the same, but still
// loads it. Remove this once Docusaurus is on a fixed release or needs none.
exports.minify = (html) => html;
