-- Supabase 대시보드의 SQL Editor에 전체를 붙여넣고 Run을 누른다. 여러 번 실행해도 안전하다.
create table if not exists public.portfolios (
  user_id uuid primary key default auth.uid() references auth.users (id) on delete cascade,
  data jsonb not null,
  rev bigint not null default 1
);

-- 로그인한 사용자가 자기 데이터만 읽고 쓸 수 있게 한다.
alter table public.portfolios enable row level security;
revoke all on public.portfolios from anon, authenticated;
grant select, insert, update on public.portfolios to authenticated;

drop policy if exists "own select" on public.portfolios;
drop policy if exists "own insert" on public.portfolios;
drop policy if exists "own update" on public.portfolios;
create policy "own select" on public.portfolios for select to authenticated
  using ((select auth.uid()) = user_id);
create policy "own insert" on public.portfolios for insert to authenticated
  with check ((select auth.uid()) = user_id);
create policy "own update" on public.portfolios for update to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);

-- 웹사이트의 주문 요청을 PC 프로그램에 전달하는 자리. 처리가 끝나면 지운다.
create table if not exists public.trade_requests (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
  action text not null,
  body jsonb not null default '{}',
  status text not null default 'pending' check (status in ('pending', 'working', 'done', 'error')),
  result jsonb,
  created_at timestamptz not null default now()
);
create index if not exists trade_requests_user on public.trade_requests (user_id, status, created_at);

alter table public.trade_requests enable row level security;
revoke all on public.trade_requests from anon, authenticated;
grant select, insert, update, delete on public.trade_requests to authenticated;

drop policy if exists "own requests" on public.trade_requests;
create policy "own requests" on public.trade_requests for all to authenticated
  using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);
