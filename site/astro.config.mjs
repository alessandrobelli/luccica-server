// The documentation site: https://alessandrobelli.github.io/raccontami-server/
// The guides are in src/content/docs; the API reference is made from ../docs/openapi.json
// (tools/export_openapi.py writes it from the server's code).
import starlight from '@astrojs/starlight'
import { defineConfig } from 'astro/config'
import starlightOpenAPI, { openAPISidebarGroups } from 'starlight-openapi'

export default defineConfig({
  site: 'https://alessandrobelli.github.io',
  base: '/raccontami-server',
  integrations: [
    starlight({
      title: 'Raccontami server',
      description: 'Build an app for the Raccontami server: sync audiobooks to their text, narrate texts, share reading positions.',
      social: [{ icon: 'github', label: 'GitHub', href: 'https://github.com/alessandrobelli/raccontami-server' }],
      editLink: { baseUrl: 'https://github.com/alessandrobelli/raccontami-server/edit/main/site/' },
      plugins: [
        starlightOpenAPI([
          {
            base: 'reference',
            schema: '../docs/openapi.json',
            sidebar: { label: 'API reference', collapsed: false },
            // no generated curl/fetch samples: they cannot pin the server's certificate, so they would
            // invite sending the token unchecked (curl -k); the guides show a client that pins it
            snippets: { operation: false },
          },
        ]),
      ],
      sidebar: [
        { label: 'Start here', items: ['', 'guides/connecting', 'guides/first-narration'] },
        {
          label: 'Guides',
          items: ['guides/words', 'guides/jobs', 'guides/sync-file', 'guides/positions', 'guides/stability'],
        },
        ...openAPISidebarGroups,
      ],
    }),
  ],
})
