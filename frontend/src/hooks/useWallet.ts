/**
 * HealChain Frontend - useWallet Hook
 * Hook for wallet connection and account management
 */

'use client';

import { useAccount, useConnect, useDisconnect, useSignMessage } from 'wagmi';
import { injected } from 'wagmi/connectors';
import { useCallback } from 'react';
import { parseError, ERROR_CODES } from '@/lib/errors';
import { authAPI, type WalletAuthProof } from '@/lib/api';

export function useWallet() {
  const { address, isConnected, chainId } = useAccount();
  const { connect, connectors, isPending: isConnecting } = useConnect();
  const { disconnect } = useDisconnect();
  const { signMessageAsync, isPending: isSigning } = useSignMessage();

  // Connect wallet
  const connectWallet = async () => {
    try {
      const injectedConnector = connectors.find((c) => c.id === 'injected' || c.id === 'metaMask');
      if (injectedConnector) {
        connect({ connector: injectedConnector });
      } else {
        connect({ connector: injected() });
      }
    } catch (error) {
      const parsed = parseError(error);
      throw new Error(parsed.message);
    }
  };

  // Sign message for backend authentication
  const signMessage = useCallback(async (message: string): Promise<string> => {
    if (!isConnected) {
      throw new Error(parseError(new Error(ERROR_CODES.WALLET_NOT_CONNECTED)).message);
    }
    try {
      const signature = await signMessageAsync({ message });
      return signature;
    } catch (error) {
      const parsed = parseError(error);
      throw new Error(parsed.message);
    }
  }, [isConnected, signMessageAsync]);

  // Request a server-issued, action/resource-bound single-use nonce, then sign it.
  const createAuthProof = useCallback(async (walletAddress: string, action: string, resource: string): Promise<WalletAuthProof> => {
    if (!isConnected) {
      throw new Error(parseError(new Error(ERROR_CODES.WALLET_NOT_CONNECTED)).message);
    }
    const { message } = await authAPI.issueNonce(walletAddress, action, resource);
    const signature = await signMessage(message);
    return { address: walletAddress, message, signature };
  }, [isConnected, signMessage]);

  return {
    address,
    isConnected,
    chainId,
    connectWallet,
    disconnect,
    signMessage,
    createAuthProof,
    isConnecting,
    isSigning,
  };
}

