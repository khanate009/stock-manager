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
