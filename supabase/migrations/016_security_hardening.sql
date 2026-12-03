-- Hardening según el linter de seguridad de Supabase (2026-12-03).
--
-- 1) Vistas SECURITY DEFINER → SECURITY INVOKER. Las 8 vistas del portal corrían con los permisos
--    del creador y salteaban RLS. Todas las tablas que leen tienen política de SELECT para
--    authenticated, así que el portal sigue funcionando y anon deja de poder leer a través de ellas.
alter view public.v_dashboard_summary            set (security_invoker = true);
alter view public.v_performance_30d              set (security_invoker = true);
alter view public.v_strategy_performance         set (security_invoker = true);
alter view public.v_effectiveness_summary        set (security_invoker = true);
alter view public.v_effectiveness_by_exit_reason set (security_invoker = true);
alter view public.v_effectiveness_by_pool        set (security_invoker = true);
alter view public.v_effectiveness_by_strategy    set (security_invoker = true);
alter view public.v_effectiveness_by_symbol      set (security_invoker = true);

-- 2) symbol_attention tenía una política ALL para public (anon incluido) y grant de SELECT a anon.
drop policy if exists "symbol_attention_all" on public.symbol_attention;
create policy "authenticated read all" on public.symbol_attention for select to authenticated using (true);
revoke all on public.symbol_attention from anon;

-- 3) Funciones SECURITY DEFINER expuestas por /rest/v1/rpc. El portal no llama a ninguna por RPC
--    (verificado: ningún .rpc( en portal/). Las de trigger conservan EXECUTE para authenticated
--    porque disparan en updates de config hechos desde el portal.
revoke execute on function public.ack_alerts(uuid[])      from anon, authenticated;
revoke execute on function public.get_config(text)        from anon, authenticated;
revoke execute on function public.get_current_equity()    from anon, authenticated;
revoke execute on function public.get_high_water_mark()   from anon, authenticated;
revoke execute on function public.fn_audit_config_change() from anon;
revoke execute on function public.fn_update_position_timestamp() from anon;

-- 4) search_path fijo en funciones SECURITY DEFINER (evita secuestro por esquemas del invocador).
alter function public.ack_alerts(uuid[])            set search_path = public;
alter function public.get_config(text)              set search_path = public;
alter function public.get_current_equity()          set search_path = public;
alter function public.get_high_water_mark()         set search_path = public;
alter function public.fn_audit_config_change()      set search_path = public;
alter function public.fn_update_position_timestamp() set search_path = public;

-- 5) El EXECUTE por defecto viene de PUBLIC, no de anon: hay que revocarlo ahí.
revoke execute on function public.ack_alerts(uuid[])      from public;
revoke execute on function public.get_config(text)        from public;
revoke execute on function public.get_current_equity()    from public;
revoke execute on function public.get_high_water_mark()   from public;
revoke execute on function public.fn_audit_config_change() from public;
revoke execute on function public.fn_update_position_timestamp() from public;
grant execute on function public.fn_audit_config_change() to authenticated;
grant execute on function public.fn_update_position_timestamp() to authenticated;
