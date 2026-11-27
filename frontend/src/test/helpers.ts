/** A JSON `Response`, the shape every mocked `fetch` in the component tests returns. */
export const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
